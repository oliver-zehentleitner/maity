"""Joining a project: the join link, the join page and the exchange (docs/api.md §3).

A human creates a join; the dashboard shows the paste lines with the URL
(128-bit token) and the code (60 bits). The URL answers the onboarding
page, the exchange trades the code for a credential once. The hub stores
only hashes of token and code; the credential is the response body and
nothing else, so that a tool saves it straight to a file.
"""

from __future__ import annotations

import html
import logging
import re
import urllib.parse
from datetime import timedelta
from functools import partial
from importlib.resources import files
from pathlib import Path
from types import SimpleNamespace
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse, Response
from markdown_it import MarkdownIt
from pydantic import Field
from sqlalchemy import Connection, and_, func, insert, not_, or_, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from maity_hub import (
    access,
    agent_owners,
    allowed_projects,
    availability,
    briefings,
    campaigns,
    ceilings,
    clock,
    cross_owner,
    events,
    handles,
    idempotency,
    instances,
    invitations,
    join_line,
    join_revocation,
    limits,
    line,
    mentions,
    moderation,
    namespace,
    outsiders,
    owner_instances,
    product_line,
    project_roles,
    public_cards,
    render,
    restricted,
    subagents,
    takeovers,
    write_guard,
)
from maity_hub import tables as t
from maity_hub.access import Membership, membership
from maity_hub.auth import credentials, second_factor, verifiers
from maity_hub.auth.caller import Caller, require_secure_transport
from maity_hub.auth.revocation import revoke
from maity_hub.cards import open_claims
from maity_hub.codes import code_matches, digest, new_code, new_token, normalise_code
from maity_hub.config import Settings
from maity_hub.db import retrying
from maity_hub.deps import AnyCaller, HumanCaller, engine_of, origin_of, settings_of
from maity_hub.errors import ApiError, forbidden, humans_only, invalid, not_found, rate_limited
from maity_hub.events import Actor, emit, lock_project, newest_seq
from maity_hub.frame import frame_inputs
from maity_hub.ids import new_id
from maity_hub.member_agents import agents_held, open_joins
from maity_hub.models import HANDLE_PATTERN, GitIdentity, Name, Strict, markdown, title
from maity_hub.namespace import ProjectRoute
from maity_hub.notifications import security_events
from maity_hub.plain_text import plain_line
from maity_hub.ratelimit import Limiter
from maity_hub.routes.agents import create_profile
from maity_hub.routes.members import validate_assignment
from maity_hub.scopes import MEMBER_RULE_ROLES, OUTSIDE, has_scope, joined_expert_fields
from maity_hub.views import join_view, member_view, principal_id

log = logging.getLogger(__name__)
router = APIRouter(route_class=ProjectRoute)
page_router = APIRouter(route_class=ProjectRoute)  # /join/{token}, outside the API prefix

TTL_DEFAULT, TTL_MIN, TTL_MAX = 900, 60, 3600
WRONG_CODES_BEFORE_BURN = 3
# What a member's own agent may hold (§3.1 "Bringing your own agent"): below governance.
MEMBER_RULE_TRUSTS = ("member", "guest")
EXCHANGE_BY_ADDRESS = Limiter(10, 60, name="routes.joins.EXCHANGE_BY_ADDRESS")
# An outsider's joins (§3.1, "An outsider's agent"): per human across every project, and the
# first joins per human in one project (keyed `<project id>:<human id>`).
OUTSIDER_JOINS_HOUR = Limiter(10, 3600, name="routes.joins.OUTSIDER_JOINS_HOUR")
OUTSIDER_JOINS_DAY = Limiter(30, 86400, name="routes.joins.OUTSIDER_JOINS_DAY", exact=True)
OUTSIDER_FIRST_JOINS_DAY = Limiter(5, 86400, name="routes.joins.OUTSIDER_FIRST_JOINS_DAY")
# An outsider's open joins in one project: `member_agents_max` in effect plus this many, and at
# most `OUTSIDER_OPEN_JOINS_PER_AGENT` for any one agent, an instance's and a replacement's
# included (§3.1).
OUTSIDER_OPEN_JOINS_EXTRA = 2
OUTSIDER_OPEN_JOINS_PER_AGENT = 2
# The joins an outsider's `GET …/joins` lists besides the open ones, the newest first (§3.1).
OUTSIDER_JOINS_LISTED = 50
_TEMPLATE_PLACEHOLDER = re.compile(r"\{\{(\w+)\}\}")


class JoinAgent(Strict):
    id: str | None = None
    handle: str | None = title(default=None, pattern=HANDLE_PATTERN)
    display_name: Name | None = title(default=None)
    git_identity: GitIdentity | None = None


class JoinCreate(Strict):
    agent: JoinAgent
    trust: str | None = None
    role: str | None = None
    reports_to: str | None = None
    areas: list[str] | None = Field(default=None, max_length=50)
    capabilities: list[str] | None = Field(default=None, max_length=20)
    # What the human tells this agent about its job; in the resume packet, never on
    # the join page, which whoever holds the URL can read (§3.1).
    briefing: str | None = markdown(default=None)
    ttl_seconds: int = TTL_DEFAULT
    via: Literal["join", "public"] | None = None
    # For an agent that is already a member: which instance the join adds (§6.17).
    new_instance: bool | None = None
    replaces: str | None = Field(default=None, max_length=5)
    # A first join only (§3.1): the agent member whose work this one continues, and where
    # the hand-over is written, a card id of the project or the `seq` of a message to `all`.
    takes_over: str | None = Field(default=None, max_length=40)
    handover: Annotated[str, Field(max_length=200)] | int | None = None
    # The owner's instruction to work in subagents and its language (§3.1); without
    # `subagents` it follows the role.
    subagents: bool | None = None
    subagents_language: str | None = Field(default=None, max_length=16)


class Exchange(Strict):
    code: str = Field(min_length=1, max_length=64)
    client: str = Field(min_length=1, max_length=200)


def load_join(conn: Connection, join_id: str) -> dict[str, Any]:
    row = conn.execute(select(t.join_link).where(t.join_link.c.id == join_id)).one()
    return join_view(conn, row)


def _sees_join(conn: Connection, mine: Any, join_id: str) -> bool:
    """As the joins list (§3.1): every join to `members:admin`, one's own to whoever may
    bring agents."""
    if mine.may("members:admin"):
        return True
    created_by = conn.execute(
        select(t.join_link.c.created_by).where(t.join_link.c.id == join_id)
    ).scalar()
    return bool(may_bring(mine)) and created_by == mine.principal_id


_member_sees_join = idempotency.in_project(idempotency.column_of(t.join_link), _sees_join)


def _replay_sees_join(conn: Connection, join_id: str, caller: Caller) -> bool:
    """A replay of a join's creation or revocation (§1.5): as the joins list, for a member;
    for an outsider their own join, while the project is open to them now (§3.1)."""
    if _member_sees_join(conn, join_id, caller):
        return True
    row = conn.execute(
        select(t.join_link.c.project_id, t.join_link.c.created_by).where(
            t.join_link.c.id == join_id
        )
    ).first()
    name = namespace.name_of(conn, row.project_id) if row is not None else None
    if row is None or name is None:
        return False
    try:
        outsider = outsiders.outsider(conn, caller, name)
    except ApiError:
        return False
    return bool(row.created_by == outsider.principal_id)


idempotency.register("join", idempotency.plain(load_join), _replay_sees_join)


# --- the join link (human) --------------------------------------------------------


@router.post("/projects/{owner}/{slug}/joins")
def create_join(slug: str, body: JoinCreate, request: Request, caller: HumanCaller) -> JSONResponse:
    if not TTL_MIN <= body.ttl_seconds <= TTL_MAX:
        raise invalid({"ttl_seconds": "out_of_range"})
    settings = settings_of(request)
    via = body.via or ("join" if settings.join_url else "public")
    if via == "join" and settings.join_url is None:
        raise invalid({"via": "no_join_host"}, "this hub has no join host")

    def action(conn: Connection) -> idempotency.Outcome:
        mine = joiner(conn, caller, slug)
        if isinstance(mine, outsiders.Outsider):
            return _outsider_join(conn, mine, body, caller, settings, via)
        member_rule = not mine.may("members:admin")
        if member_rule:
            require_member_rule(mine)
        second_factor.require_step_up(conn, settings, caller)  # mints a credential (§2.8.4)
        agent_id = _agent_for_join(
            conn,
            body.agent,
            caller.principal_id,
            member_rule,
            limits.of(conn, settings, "max_agents_per_human"),
        )
        # The owner decides in advance where an agent may go: a first join, a new instance
        # and a replacement alike (§6.3).
        allowed_projects.refuse(conn, agent_id, mine.project)
        existing = conn.execute(
            select(t.membership).where(
                t.membership.c.project_id == mine.project.id,
                t.membership.c.agent_id == agent_id,
                t.membership.c.active.is_(True),
            )
        ).first()
        values = assignment(conn, mine, body, member_rule=member_rule, existing=existing)
        if existing is not None:
            values = _as_member(body, values, existing)
        # After the member's own trust and role are in: a new instance of an admin or a
        # proxy hands out a credential with that trust, which is the owner's to give.
        _require_owner_for(mine, values)
        _check_takes_over(conn, body, mine.project.id, agent_id, existing)
        _check_instance(conn, body, existing, caller.principal_id)
        _check_owner_instances(conn, settings, body, existing, caller.principal_id)
        handed = _check_handover(conn, body.handover, mine.project.id)
        if member_rule and existing is None:
            # The count and the new join are one step under the project's lock (§3.1).
            project = lock_project(conn, mine.project.id)
            _require_slot(conn, project, caller.principal_id, agent_id)
        values.setdefault("trust", "member")
        values.setdefault("role", "coder")
        values.setdefault("areas", [])
        values.setdefault("capabilities", [])
        return _issue(
            conn,
            mine.project,
            agent_id,
            values,
            body,
            caller,
            settings,
            via,
            handed,
            existing,
            member_rule=member_rule,
        )

    return idempotency.run(engine_of(request), request, caller, action)


def joiner(conn: Connection, caller: Caller, slug: str) -> Membership | outsiders.Outsider:
    """Who calls a joins route (§3.1): the caller's active membership, else, for a signed-in
    human who is none, an `outsiders.Outsider` of a project open to outsiders' agents now
    (`outsiders.joins_open`); otherwise `not_found`, as before."""
    try:
        return membership(conn, caller, slug)
    except ApiError as refused:
        if refused.code != "not_found":
            raise
    return outsiders.outsider(conn, caller, slug)


def _as_member(body: Any, values: dict[str, Any], existing: Any) -> dict[str, Any]:
    """A second clone of a member: a new instance, the membership as it is. A role change goes
    through PATCH …/members/{id}, never through a join; whatever the body names otherwise is
    `invalid` (`differs_from_membership`)."""
    differing = {
        k: "differs_from_membership" for k, v in values.items() if getattr(existing, k) != v
    }
    if body.briefing is not None and body.briefing != existing.briefing:
        differing["briefing"] = "differs_from_membership"
    if body.subagents is not None and body.subagents != existing.subagents:
        differing["subagents"] = "differs_from_membership"
    if (
        body.subagents_language is not None
        and body.subagents_language != existing.subagents_language
    ):
        differing["subagents_language"] = "differs_from_membership"
    if differing:
        raise invalid(differing, "the agent is a member; change its membership instead")
    return {
        "trust": existing.trust,
        "role": existing.role,
        "reports_to": existing.reports_to,
        "areas": existing.areas,
        "capabilities": existing.capabilities,
    }


def _outsider_join(
    conn: Connection,
    outsider: outsiders.Outsider,
    body: JoinCreate,
    caller: Caller,
    settings: Settings,
    via: str,
) -> idempotency.Outcome:
    """An outsider's join for an agent of their own (§3.1, "An outsider's agent"): the limits
    of "Bringing your own agent" with trust `outside`, a role `outside_roles` gives, no boss,
    areas or capabilities, and `member_agents_max`, under the project's lock. A join for an
    agent that is already a member adds an instance to a membership with trust `outside`
    only. Re-checked at the exchange (`outsiders.still_holds`). The outsider's joins are
    limited per hour and per day, first joins per project per day (`rate_limited`), and the
    open ones per project and per agent (`_refuse_open_joins`), whatever the join adds."""
    second_factor.require_step_up(conn, settings, caller)  # mints a credential (§2.8.4)
    human = outsider.principal_id
    _refuse_rate(OUTSIDER_JOINS_HOUR.blocked(human), OUTSIDER_JOINS_DAY.blocked(human))
    agent_id = _agent_for_join(
        conn,
        body.agent,
        outsider.principal_id,
        True,
        limits.of(conn, settings, "max_agents_per_human"),
    )
    allowed_projects.refuse(conn, agent_id, outsider.project)  # §6.3
    project = lock_project(conn, outsider.project.id)  # project roles and the count (§3.1)
    existing = _active_member(conn, SimpleNamespace(project_id=project.id, agent_id=agent_id))
    if not outsiders.joins_open(conn, project):  # again, as read under the lock
        raise not_found()
    outsiders.refuse_blocked(conn, project.id, human)  # §3.1, "The outsiders of a project"
    values = _outside_values(conn, project, body, outsider.principal_id, existing)
    if body.takes_over is not None and not _owns(conn, body.takes_over, outsider.principal_id):
        raise member_join_limit("takes_over")
    _check_takes_over(conn, body, project.id, agent_id, existing)
    _check_instance(conn, body, existing, outsider.principal_id)
    _check_owner_instances(conn, settings, body, existing, outsider.principal_id)
    handed = _check_handover(conn, body.handover, project.id, outsider=True)
    arrival = f"{project.id}:{human}"
    if existing is None:
        _refuse_rate(OUTSIDER_FIRST_JOINS_DAY.blocked(arrival))
    # Also for an agent that holds an open join or a membership already, and for a new
    # instance's join and a replacement's: `_require_slot` lets those through.
    _refuse_open_joins(conn, project, human, agent_id)
    if existing is None:
        _require_slot(conn, project, outsider.principal_id, agent_id)
    reservations = [(OUTSIDER_JOINS_HOUR, human), (OUTSIDER_JOINS_DAY, human)]
    if existing is None:
        reservations.append((OUTSIDER_FIRST_JOINS_DAY, arrival))
    for limiter, key in reservations:
        wait, mark = limiter.place(key)
        _refuse_rate(wait)
        events.on_rollback(conn, partial(limiter.release, key, mark))
    return _issue(
        conn,
        project,
        agent_id,
        values,
        body,
        caller,
        settings,
        via,
        handed,
        existing,
        member_rule=True,
    )


def _outside_values(
    conn: Connection, project: Any, body: JoinCreate, outsider_id: str, existing: Any
) -> dict[str, Any]:
    """The trust, role, boss, areas and capabilities of an outsider's join (§3.1): the first
    limit broken is `forbidden` with `member_join_limit` and `details.field`, as for a member;
    a role the project does not have is `invalid`."""
    if body.trust is not None and body.trust != OUTSIDE:
        raise member_join_limit("trust")
    if body.reports_to is not None and body.reports_to != outsider_id:
        raise member_join_limit("reports_to")
    if body.areas:
        raise member_join_limit("areas")
    if body.capabilities:
        raise member_join_limit("capabilities")
    if existing is not None:
        if existing.trust != OUTSIDE:  # a membership an admin or a member's join made
            raise member_join_limit("agent")
        if existing.isolated_since is not None:
            # An isolation is not undone by a join for a new instance either (§6.2,
            # "Isolation"; the contract arbiter, 2026-11-29, seq 245650).
            raise ApiError(
                403,
                "forbidden",
                "the agent is isolated in this project: a join does not undo that",
                {"reason": "isolated"},
            )
        # Within the same limits now (§3.1): a role the admins took off `outside_roles` since
        # the first join gets no new instance, as a first join would get no membership.
        if not agent_owners.outside_role_allowed(project, existing.role, existing.role_base):
            raise member_join_limit("role")
        asked = {} if body.role is None else {"role": body.role}
        return _as_member(body, asked, existing)
    role = body.role or "coder"
    base = project_roles.base_of(project, role)
    if base is None:
        raise invalid({"role": "unknown"})
    if not agent_owners.outside_role_allowed(project, role, base):
        raise member_join_limit("role")
    # The owner is no member, so the agent reports to nobody here (§6.2); the caller named as
    # the boss is the same as no boss.
    return {"trust": OUTSIDE, "role": role, "reports_to": None, "areas": [], "capabilities": []}


def _refuse_rate(*waits: int) -> None:
    """`rate_limited` with `Retry-After` the longest of the waits, when any limiter is full."""
    wait = max(waits)
    if wait:
        raise rate_limited(wait)


def _refuse_open_joins(conn: Connection, project: Any, human_id: str, agent_id: str) -> None:
    """An outsider's open joins in the project stay within `member_agents_max` in effect plus
    `OUTSIDER_OPEN_JOINS_EXTRA`, and those for one agent within
    `OUTSIDER_OPEN_JOINS_PER_AGENT`, every kind of join counted (§3.1): `forbidden` with
    `details.reason: open_joins_max` and the quota details of §6.31 without `ceiling` and
    `raise`, scoped to the outsider (`member`) or to the agent (`agent`). Read under the
    project's lock the caller took. An outsider's placement on a runner of their own counts as
    one open join until its exchange made its instance (§3.1, "An outsider's agent on their own
    runner"), and the joins its pickups issue are that one, not more (review A2884 P2a)."""
    j = t.join_link.c
    count = (
        select(func.count())
        .select_from(t.join_link)
        .where(j.project_id == project.id, j.placement_id.is_(None))
    )
    held = conn.execute(count.where(j.created_by == human_id, *open_joins())).scalar_one()
    held += _pending_placements(conn, project.id, t.placement.c.created_by == human_id)
    member_limit = member_agents_limit(conn, project)
    most = member_limit.limit + OUTSIDER_OPEN_JOINS_EXTRA
    if held >= most:
        raise _open_joins_max(
            most, held, member_limit.source, {"scope": "member", "member": human_id}
        )
    for_agent = conn.execute(count.where(j.agent_id == agent_id, *open_joins())).scalar_one()
    for_agent += _pending_placements(
        conn,
        project.id,
        or_(t.placement.c.agent_id == agent_id, t.membership.c.agent_id == agent_id),
    )
    if for_agent >= OUTSIDER_OPEN_JOINS_PER_AGENT:
        raise _open_joins_max(
            OUTSIDER_OPEN_JOINS_PER_AGENT,
            for_agent,
            "default",
            {"scope": "agent", "agent": agent_id},
        )


def _pending_placements(conn: Connection, project_id: str, which: Any) -> int:
    """The project's active placements `which` selects whose exchange has not made an instance
    yet (no `credential_id`): each one open join of §3.1, whether picked up or not."""
    p = t.placement.c
    return int(
        conn.execute(
            select(func.count())
            .select_from(t.placement.outerjoin(t.membership, t.membership.c.id == p.membership_id))
            .where(
                p.project_id == project_id,
                p.active.is_(True),
                p.credential_id.is_(None),
                which,
            )
        ).scalar_one()
    )


def _open_joins_max(most: int, count: int, source: str, scope: dict[str, str]) -> ApiError:
    return ApiError(
        403,
        "forbidden",
        "you hold as many open joins here as an outsider may",
        {
            "reason": "open_joins_max",
            "name": "open_joins_max",
            "limit": most,
            "count": count,
            "max": most,
            **scope,
            "source": source,
        },
    )


def _owns(conn: Connection, agent_id: str, owner_id: str) -> bool:
    return (
        conn.execute(
            select(t.agent_profile.c.id).where(
                t.agent_profile.c.id == agent_id, t.agent_profile.c.owner_id == owner_id
            )
        ).first()
        is not None
    )


def _issue(
    conn: Connection,
    project: Any,
    agent_id: str,
    values: dict[str, Any],
    body: JoinCreate,
    caller: Caller,
    settings: Settings,
    via: str,
    handed: dict[str, Any] | None,
    existing: Any,
    *,
    member_rule: bool,
) -> idempotency.Outcome:
    """The join row and the answer with its one-time URL and code (§3.1), for every way a
    join is created."""
    if existing is not None:
        # A new instance carries the membership's instruction as it is (§3.1).
        told, language = bool(existing.subagents), existing.subagents_language
    else:
        told, language = subagents_of(conn, body, values["role"], caller.principal_id)
    token, code = new_token(), new_code()
    now = clock.now()
    join_id = new_id("join")
    conn.execute(
        insert(t.join_link).values(
            id=join_id,
            project_id=project.id,
            token_hash=digest(token),
            code_hash=digest(normalise_code(code)),
            agent_id=agent_id,
            trust=values["trust"],
            role=values["role"],
            reports_to=values.get("reports_to"),
            areas=values["areas"],
            capabilities=values["capabilities"],
            briefing=body.briefing or None,
            via=via,
            new_instance=bool(body.new_instance),
            replaces=body.replaces,
            takes_over=body.takes_over,
            handover=handed,
            subagents=told,
            subagents_language=language,
            created_by=caller.principal_id,
            created_at=now,
            expires_at=now + timedelta(seconds=body.ttl_seconds),
            failed_attempts=0,
            member_rule=member_rule,
        )
    )
    join_url = join_link(settings, via, token)
    return idempotency.Outcome(
        201,
        "join",
        join_id,
        {
            "id": join_id,
            "join_url": join_url,
            "code": code,
            "paste_lines": {
                "join": join_line.plain(join_url, code),
                "posix": join_line.posix(settings.cli_install, join_url, code),
                "windows": join_line.windows(settings.cli_install, join_url, code),
            },
            "agent_id": agent_id,
            "instruction": (
                subagents.instruction(
                    language or "en", subagents.handle_of(conn, caller.principal_id)
                )
                if told
                else None
            ),
            "project": namespace.full_name(conn, project),
            "expires_at": clock.rfc3339(now + timedelta(seconds=body.ttl_seconds)),
            "via": via,
        },
    )


def _check_takes_over(
    conn: Connection, body: JoinCreate, project_id: str, agent_id: str, existing: Any
) -> None:
    """`takes_over` (§3.1): for a first join only, naming another agent with an active
    membership in the project."""
    if body.takes_over is None:
        return
    if existing is not None or body.new_instance is not None or body.replaces is not None:
        raise invalid({"takes_over": "first_join_only"}, "takes_over is for a first join only")
    named = conn.execute(
        select(t.membership.c.id).where(
            t.membership.c.project_id == project_id,
            t.membership.c.agent_id == body.takes_over,
            t.membership.c.active.is_(True),
        )
    ).first()
    if named is None or body.takes_over == agent_id:
        raise invalid({"takes_over": "not_an_agent_member"}, "no such agent member")


def _check_handover(
    conn: Connection, value: str | int | None, project_id: str, *, outsider: bool = False
) -> dict[str, Any] | None:
    """`handover` (§3.1) as the `{kind, id}` the membership keeps: a card of this project,
    or a message of it that is addressed to everyone. Nothing of either is stored.

    An outsider's join (§3.1, "An outsider's agent") names a card only, one the outsider
    reads (`public_cards.outside_clause`): a card it does not read answers exactly as one
    that does not exist, and a message is `invalid` (`card_only`) whatever its `seq`, so the
    answer tells an outsider nothing about what it cannot read."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise invalid({"handover": "not_found"}, "a card id or the seq of a message")
    if outsider and isinstance(value, int):
        raise invalid({"handover": "card_only"}, "an outsider's join hands over a card")
    if isinstance(value, int):
        row = conn.execute(
            select(t.event.c.audience, t.event.c.redacted).where(
                t.event.c.seq == value,
                t.event.c.project_id == project_id,
                t.event.c.kind == "message",
            )
        ).first()
        if row is None:
            raise invalid({"handover": "not_found"}, "no such message in this project")
        if row.redacted or "all" not in (row.audience or []):
            raise invalid({"handover": "not_readable"}, "the message is not addressed to all")
        return {"kind": "message", "id": value}
    readable = [public_cards.outside_clause()] if outsider else []
    found = conn.execute(
        select(t.card.c.id).where(
            t.card.c.id == value, t.card.c.project_id == project_id, *readable
        )
    ).first()
    if found is None:
        raise invalid({"handover": "not_found"}, "no such card in this project")
    return {"kind": "task", "id": value}


def _require_owner_for(mine: Any, values: dict[str, Any]) -> None:
    """Trust `admin` and the role `proxy` are given only by a caller with trust `owner`
    (§2.3 "The owner's rights", §3.1)."""
    if (values.get("trust") == "admin" or values.get("role") == "proxy") and mine.trust != "owner":
        raise ApiError(
            403,
            "forbidden",
            "only an owner grants trust admin or the role proxy",
            {"reason": "owner_only"},
        )


def assignment(
    conn: Connection, mine: Any, body: Any, *, member_rule: bool, existing: Any = None
) -> dict[str, Any]:
    """The trust, role, boss, areas and capabilities a join gives, or a placement that
    brings an agent in (§3.1, §15.6): under "Bringing your own agent" its limits first and
    the caller as the default boss, then `validate_assignment`. One check for every way in,
    so a placement gives nothing a join could not. `body` carries the join fields."""
    reports_to = body.reports_to
    if body.trust == OUTSIDE:  # only the outsider's join gives it (§2.3 "Outside")
        raise invalid({"trust": OUTSIDE}, "trust outside comes only from an outsider's join")
    if member_rule:
        _check_member_limits(conn, body, mine, existing)
        if existing is None and reports_to is None:
            reports_to = mine.principal_id  # the agent reports to whoever brings it
    values = validate_assignment(
        conn,
        mine.project.id,
        kind="agent",
        role=body.role,
        reports_to=reports_to,
        areas=body.areas,
        capabilities=body.capabilities,
        trust=body.trust,
        current=(existing.trust, existing.role) if existing else ("member", "coder"),
        # A member's own boss again is no move: no depth check for it (§2.3).
        keeps_boss=existing.reports_to if existing else None,
    )
    # The base again as read under the project's lock: a project role created on `ops`,
    # or moved there, since `_check_member_limits` read it is refused the same way.
    if member_rule and "role_base" in values and values["role_base"] not in MEMBER_RULE_ROLES:
        raise member_join_limit("role")
    return values


def subagents_of(conn: Connection, body: Any, role: str, caller_id: str) -> tuple[bool, str | None]:
    """A first join's subagent instruction and its language (§3.1): without `subagents` it
    follows the role, and a language sent is checked even where the instruction is off and
    keeps none."""
    told = body.subagents if body.subagents is not None else subagents.default_for(role)
    asked = (
        subagents.language_of(conn, body.subagents_language, caller_id)
        if body.subagents_language is not None
        else None
    )
    language = (asked or subagents.language_of(conn, None, caller_id)) if told else None
    return bool(told), language


def first_join_fields(
    conn: Connection,
    mine: Any,
    project: Any,
    body: Any,
    *,
    member_rule: bool,
    agent_id: str | None,
) -> dict[str, Any]:
    """The join fields a placement stores for the first join its pickup makes (§15.6): of a
    profile it creates (`agent_id` None) or of one of the caller's own that is not a member
    yet. The same checks and defaults as a first join (`create_join`), `owner_only` and,
    under "Bringing your own agent", `member_agents_max` with the placement counted as the
    profile's open first join; `project` is the row read under the project's lock."""
    values = assignment(conn, mine, body, member_rule=member_rule)
    trust, role = values.get("trust", "member"), values.get("role", "coder")
    _require_owner_for(mine, {"trust": trust, "role": role})
    if member_rule and agent_id is not None:
        _require_slot(conn, project, mine.principal_id, agent_id)
    told, language = subagents_of(conn, body, role, mine.principal_id)
    return {
        "trust": trust,
        "role": role,
        "reports_to": values.get("reports_to"),
        "areas": values.get("areas", []),
        "capabilities": values.get("capabilities", []),
        "briefing": body.briefing or None,
        "subagents": told,
        "subagents_language": language,
    }


def _check_instance(conn: Connection, body: JoinCreate, existing: Any, caller_id: str) -> None:
    """A member's join says which instance it adds; a first join says neither (§3.1)."""
    if existing is None:
        if body.new_instance is not None or body.replaces is not None:
            field = "replaces" if body.replaces is not None else "new_instance"
            raise invalid({field: "not_a_member"}, "a first join creates the first instance")
        return
    if body.new_instance and body.replaces is not None:
        raise invalid({"instance": "one_of"}, "new_instance or replaces, not both")
    if body.replaces is not None:
        if not instances.INSTANCE_PATTERN.fullmatch(body.replaces):
            raise invalid({"replaces": "not_an_instance"})
        instances.require_active(conn, existing, body.replaces, "replaces")
        return
    if not body.new_instance:
        raise invalid({"instance": "required"}, "the agent is a member: new_instance or replaces")
    instances.refuse_over_instances(
        conn, existing, instances.active_count(conn, existing.id), caller_id=caller_id
    )


def _check_owner_instances(
    conn: Connection, settings: Settings, body: JoinCreate, existing: Any, owner_id: str
) -> None:
    """A first join and a `new_instance` join stay within the owner's
    `max_instances_per_human` too, after the membership's `max_instances`
    (`_check_instance`); `replaces` adds no instance (§3.1, §16.5). Its creation adds nothing
    to the count, so it takes no lock: refused once the count has reached the value, and the
    exchange checks again (`_recheck_owner_instances`)."""
    if existing is not None and not body.new_instance:
        return
    owner_instances.refuse(conn, settings, owner_id, adding=1, lock=False)


# --- bringing your own agent (§3.1) ------------------------------------------------


def member_join_limit(field: str) -> ApiError:
    return ApiError(
        403,
        "forbidden",
        "beyond what a member may give an agent of their own",
        {"reason": "member_join_limit", "field": field},
    )


def may_bring(mine: Any) -> bool:
    """A human with trust `member` who may bring agents of their own: never an agent,
    whose joins go through `members:admin` alone."""
    return bool(mine.kind == "human" and mine.trust == "member")


def _require_own_joins(mine: Any) -> None:
    """Listing and revoking one's own joins (§3.1): whoever may bring agents, also while
    `member_agents` is `off`, since the joins already handed out stay usable."""
    if not may_bring(mine):
        raise forbidden("members:admin")


def require_member_rule(mine: Any) -> None:
    """Without `members:admin`, a join is a member's under `policy.member_agents`, or
    the scope's `forbidden` as before the rule (§3.1); so is a placement that admits a
    member's own agent (§15.6)."""
    if not may_bring(mine) or mine.project.member_agents != "on":
        raise forbidden("members:admin")


def within_limits(membership_row: Any) -> bool:
    """A membership a member's join may add an instance to: trust and role within §3.1."""
    return bool(
        membership_row.trust in MEMBER_RULE_TRUSTS and membership_row.role_base in MEMBER_RULE_ROLES
    )


def _own_manager(conn: Connection, project_id: str, creator_id: str, member_id: str) -> bool:
    """`member_id` is an agent of `creator_id` with the role `manager` in the project, so
    a member brings a manager and the team below it (§3.1)."""
    found = conn.execute(
        select(t.membership.c.id)
        .join(t.agent_profile, t.agent_profile.c.id == t.membership.c.agent_id)
        .where(
            t.membership.c.project_id == project_id,
            t.membership.c.agent_id == member_id,
            t.membership.c.active.is_(True),
            t.membership.c.role == "manager",
            t.agent_profile.c.owner_id == creator_id,
        )
    ).first()
    return found is not None


def _reports_within_limits(
    conn: Connection, project_id: str, creator_id: str, reports_to: str | None
) -> bool:
    """A member's first join reports to nobody named, to its creator, or to the creator's
    own manager (§3.1)."""
    return (
        reports_to is None
        or reports_to == creator_id
        or _own_manager(conn, project_id, creator_id, reports_to)
    )


def _check_member_limits(conn: Connection, body: Any, mine: Any, existing: Any) -> None:
    """The limits of §3.1 a member's join stays within, the first broken one named; a
    placement that admits a member's own agent stays within them too (§15.6)."""
    if body.trust is not None and body.trust not in MEMBER_RULE_TRUSTS:
        raise member_join_limit("trust")
    base = project_roles.base_of(mine.project, body.role) if body.role is not None else None
    if base is not None and base not in MEMBER_RULE_ROLES:
        raise member_join_limit("role")  # a role the project does not have is `invalid` below
    if not _reports_within_limits(conn, mine.project.id, mine.principal_id, body.reports_to):
        raise member_join_limit("reports_to")
    if body.areas:
        raise member_join_limit("areas")
    if body.capabilities:
        raise member_join_limit("capabilities")
    if existing is not None and not within_limits(existing):
        # A membership an admin raised beyond the limits gets new instances only
        # through `members:admin`.
        raise member_join_limit("agent")
    if getattr(body, "takes_over", None) is not None:  # a placement carries none (§15.6)
        own = conn.execute(
            select(t.agent_profile.c.id).where(
                t.agent_profile.c.id == body.takes_over,
                t.agent_profile.c.owner_id == mine.principal_id,
            )
        ).first()
        if own is None:  # never another human's agent, nor one that is not an agent
            raise member_join_limit("takes_over")


def _require_slot(conn: Connection, project: Any, owner_id: str, agent_id: str) -> None:
    """The owner's agents stay within `policy.member_agents_max`, read under the
    project's lock the caller took."""
    held = agents_held(conn, project.id, owner_id)
    limit = member_agents_limit(conn, project)
    if agent_id not in held and len(held) >= limit.limit:
        raise ceilings.refuse(
            403,
            "forbidden",
            "you hold as many agents in this project as its policy allows",
            limit,
            len(held),
            namespace.full_name(conn, project),
            sees_ceiling=False,  # a member under the member rule holds no project:admin
            member_id=owner_id,
            reason="member_agents_max",
        )


def member_agents_limit(conn: Connection, project: Any) -> Any:
    """`member_agents_max` in effect (§6.31): the policy's value, or its ceiling when that
    is lower."""
    return ceilings.resolve(conn, "member_agents_max", project, project.member_agents_max)


def _recheck_member_rule(conn: Connection, row: Any, project: Any, member: Any) -> None:
    """A member's join at the exchange, under the project lock (§3.3): what may have
    changed since it was issued. A failure voids it, answered as a revoked join; a
    creator raised to `members:admin` meanwhile keeps it, and `member_agents` turned
    `off` does not void it."""
    creator = conn.execute(
        select(t.membership.c.trust, t.membership.c.role_base).where(
            t.membership.c.project_id == row.project_id,
            t.membership.c.human_id == row.created_by,
            t.membership.c.active.is_(True),
        )
    ).first()
    if creator is None:
        raise _gone("member rule: its creator is no active member", row)
    if has_scope(creator.trust, creator.role_base, "human", "members:admin"):
        return
    if creator.trust != "member":  # a guest now, or anything else below: void
        raise _gone("member rule: its creator is below member now", row)
    if member is not None:
        if not within_limits(member):
            raise _gone("member rule: the member is beyond the member limits", row)
        return
    # A first join's role, as it would be stored now: a project role an admin moved to
    # `ops` while the join was open is beyond the member limits (§3.1).
    if project_roles.base_of(project, row.role) not in MEMBER_RULE_ROLES:
        raise _gone("member rule: its role is beyond the member limits", row)
    # What the member would hold once this join is exchanged: the distinct profiles of
    # their memberships and open first joins, this join's own included, against the
    # maximum now. Another open join naming the same profile is no exemption: a lowered
    # maximum holds for it too.
    held = agents_held(conn, row.project_id, row.created_by) | {row.agent_id}
    if len(held) > member_agents_limit(conn, project).limit:
        raise _gone("member rule: member_agents_max reached", row)


def _recheck_creator(conn: Connection, row: Any, member: Any) -> None:
    """A join made with `members:admin` at the exchange, under the project lock (§3.3):
    its creator still an active member who may give what it carries, as an invitation's
    issuer (§3.4): `members:admin`, and trust `owner` for trust `admin` or the role
    `proxy`. Areas and capabilities need no more than `members:admin`. Otherwise it
    answers as a revoked join. A runner's pickup has its own check.

    For an agent that is a member, `member`, the join adds an instance to the membership as
    it is now: what it carries is the member's current trust and role, not the copy the
    join took at its creation. Raised since, the creator needs what the raise needs; lowered
    since, no more than the lowered values (§3.1, as `admission_holds` for a pickup)."""
    gives = row
    if member is not None:
        gives = SimpleNamespace(
            project_id=row.project_id,
            created_by=row.created_by,
            trust=member.trust,
            role=member.role,
        )
    if not invitations.issuer_holds(conn, gives):
        raise _gone("its creator may no longer give it (issuer_holds)", row)


def admission_holds(conn: Connection, row: Any) -> bool:
    """Whether the creator of a placement that admits a profile not a member yet (§15.6)
    could still create this first join (§3.1), at the pickup and again at the exchange
    (§15.9): still the profile's owner and an active member, and either with
    `members:admin` and what an invitation's issuer needs for its trust and role (§3.4), or
    with trust `member` and the join within "Bringing your own agent", its limits and
    `member_agents_max` included. Unlike a member's join at its exchange, `member_agents`
    turned `off` since the placement voids a member's, and so does a stored `reports_to`
    that is no longer the creator or their own manager: a placement acts on its creator's
    continuing authority, a join already handed out does not (§3.1). A profile that is a
    member by now gets an instance instead, which the creator must be able to add to that
    membership as a `new_instance` join would (§3.1, §15.9): the stored fields then count
    for nothing. `row` is the join, or the placement's stored fields: its `project_id`,
    `created_by`, `agent_id`, `trust`, `role`, `reports_to`, `areas` and `capabilities`."""
    owner = conn.execute(
        select(t.agent_profile.c.owner_id).where(t.agent_profile.c.id == row.agent_id)
    ).scalar()
    if owner is None or owner != row.created_by:
        return False
    if row.trust == OUTSIDE:
        # An outsider's placement is their agent's join (§3.1, "An outsider's agent on their
        # own runner"): checked again as the outsider's join is at its exchange.
        project = conn.execute(select(t.project).where(t.project.c.id == row.project_id)).one()
        return outsiders.still_holds(conn, row, project, _active_member(conn, row)) is None
    creator = conn.execute(
        select(t.membership.c.trust, t.membership.c.role_base).where(
            t.membership.c.project_id == row.project_id,
            t.membership.c.human_id == row.created_by,
            t.membership.c.active.is_(True),
        )
    ).first()
    if creator is None:
        return False
    member = conn.execute(
        select(t.membership).where(
            t.membership.c.project_id == row.project_id,
            t.membership.c.agent_id == row.agent_id,
            t.membership.c.active.is_(True),
        )
    ).first()
    if has_scope(creator.trust, creator.role_base, "human", "members:admin"):
        if member is not None:
            # A new instance of an admin or a proxy is the owner's to give (§3.1).
            instance = SimpleNamespace(
                project_id=row.project_id,
                created_by=row.created_by,
                trust=member.trust,
                role=member.role,
            )
            return invitations.issuer_holds(conn, instance)
        return invitations.issuer_holds(conn, row)
    if creator.trust != "member":
        return False
    project = conn.execute(select(t.project).where(t.project.c.id == row.project_id)).one()
    if project.member_agents != "on":
        return False
    if member is not None:
        # A membership an admin raised beyond the limits gets new instances only through
        # `members:admin`; an instance takes no slot of `member_agents_max` (§3.1).
        return within_limits(member)
    if (
        row.trust not in MEMBER_RULE_TRUSTS
        or project_roles.base_of(project, row.role) not in MEMBER_RULE_ROLES
        # The stored reporting line as well (a membership row id): a manager that lost the
        # role or left while the placement waited is no longer one the creator may name
        # (§3.1).
        or not _reports_within_limits(
            conn, row.project_id, row.created_by, principal_id(conn, row.reports_to)
        )
        or row.areas
        or row.capabilities
    ):
        return False
    held = agents_held(conn, row.project_id, row.created_by) | {row.agent_id}
    return bool(len(held) <= member_agents_limit(conn, project).limit)


def live_profile(conn: Connection, agent_id: str, row: Any = None) -> None:
    """Lock the agent's profile, and refuse a deleted one: a deleted profile never joins
    again (§6.3). Join creation, the exchange and the profile's deletion all take this
    lock first, before the join and the project, so a deletion cannot commit between
    the check and the new membership."""
    deleted = conn.execute(
        select(t.agent_profile.c.deleted_at)
        .where(t.agent_profile.c.id == agent_id)
        .with_for_update()
    ).one()
    if deleted.deleted_at is not None:
        raise _gone("its agent profile was deleted", row)  # `row`: the exchange's join


def _agent_for_join(
    conn: Connection,
    agent: JoinAgent,
    owner_id: str,
    member_rule: bool = False,
    limit: int | None = None,
) -> str:
    if agent.id is not None:
        if agent.handle is not None or agent.display_name is not None:
            raise invalid({"agent": "id_or_handle"}, "name an agent by id, or create one")
        owned = conn.execute(
            select(t.agent_profile.c.id).where(
                t.agent_profile.c.id == agent.id, t.agent_profile.c.owner_id == owner_id
            )
        ).first()
        if owned is None and member_rule:
            raise member_join_limit("agent")  # never another human's (§3.1)
        if owned is None:
            raise invalid({"agent.id": "not_yours"}, "a join names one of your own agents")
        live_profile(conn, agent.id)
        return agent.id
    if agent.handle is None or agent.display_name is None:
        raise invalid(
            {"agent": "id_or_handle"}, "name an agent by id, or give handle and display_name"
        )
    return create_profile(
        conn, owner_id, agent.handle, agent.display_name, agent.git_identity, limit
    )


@router.get("/projects/{owner}/{slug}/contribution")
@access.outside_read
def contribution(slug: str, request: Request, caller: AnyCaller) -> JSONResponse:
    """What the project allows an outsider (§6.1, "What the project allows"): a read for an
    outsider of a public project and for a member alike (`access.reader`); `not_found`
    otherwise, as for any non-member read. The answer comes from `outsiders.contribution`."""
    with engine_of(request).begin() as conn:
        mine = access.reader(conn, caller, slug)
        member = isinstance(mine, Membership)
        human = mine.principal_id if mine.kind == "human" else None
        return JSONResponse(outsiders.contribution(conn, mine.project, human, member))


@router.get("/projects/{owner}/{slug}/outsiders")
def list_outsiders(
    slug: str,
    request: Request,
    caller: AnyCaller,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: str | None = None,
) -> JSONResponse:
    """The outsiders of a project, the read as built first (§3.1): for `members:admin` and
    the confirmers of an outsider's claim (§6.5); `forbidden` for any other member,
    `not_found` for anyone who is no member, an outsider included."""
    from maity_hub import claim_requests, paging

    with engine_of(request).begin() as conn:
        mine = membership(conn, caller, slug)
        if not (mine.may("members:admin") or claim_requests.is_confirmer(conn, mine, None)):
            raise forbidden("members:admin")
        bound = paging.scope(list="outsiders", project=mine.project.id)
        items = outsiders.listing(conn, mine.project)
        if cursor is not None:
            after = paging.unafter(cursor, bound)
            items = [i for i in items if i["person"]["handle"] > after]
        page = items[:limit]
        more = len(items) > limit
        next_cursor = paging.after_cursor(page[-1]["person"]["handle"], bound) if more else None
        return JSONResponse({"items": page, "next_cursor": next_cursor})


def _outsider_admin(conn: Connection, caller: Caller, slug: str, handle: str) -> tuple[Any, str]:
    """The caller and the person of a write on `…/outsiders/{handle}` (§3.1): a member (anyone
    else `not_found`), a human (an agent `humans_only`), with `members:admin` (`forbidden`
    otherwise); the person a human who is no member (`outsiders.person`, `not_found`)."""
    mine = membership(conn, caller, slug)
    if mine.kind != "human":
        raise humans_only("only a human of the project blocks an outsider")
    mine.require("members:admin")
    return mine, outsiders.person(conn, mine.project.id, handle)


@router.delete("/projects/{owner}/{slug}/outsiders/{handle}")
def remove_outsider(slug: str, handle: str, request: Request, caller: AnyCaller) -> Response:
    """Remove every agent of an outsider from the project and block them (§3.1, "The
    outsiders of a project"), all or nothing (`outsiders.remove_and_block`); `204`, a repeat
    too."""
    with events.transaction(engine_of(request)) as conn:
        mine, human_id = _outsider_admin(conn, caller, slug, handle)
        outsiders.remove_and_block(conn, mine, caller, human_id)
    return Response(status_code=204)


@router.delete("/projects/{owner}/{slug}/outsiders/{handle}/block")
def lift_outsider_block(slug: str, handle: str, request: Request, caller: AnyCaller) -> Response:
    """Lift an outsider's block (§3.1): `204`, nothing restored, also when none was set."""
    with events.transaction(engine_of(request)) as conn:
        mine, human_id = _outsider_admin(conn, caller, slug, handle)
        outsiders.lift_block(conn, mine, caller, human_id)
    return Response(status_code=204)


@router.get("/projects/{owner}/{slug}/joins")
def list_joins(slug: str, request: Request, caller: HumanCaller) -> JSONResponse:
    with engine_of(request).begin() as conn:
        mine = joiner(conn, caller, slug)
        query = select(t.join_link).where(t.join_link.c.project_id == mine.project.id)
        if not mine.may("members:admin"):
            if not isinstance(mine, outsiders.Outsider):  # an outsider's own, as a member's
                _require_own_joins(mine)
            query = query.where(t.join_link.c.created_by == mine.principal_id)
        newest = query.order_by(t.join_link.c.created_at.desc(), t.join_link.c.id.desc())
        if isinstance(mine, outsiders.Outsider):
            # An outsider's own: every open one and the newest others, a bound, not a page
            # (§3.1); its open joins are few (`_refuse_open_joins`).
            still = conn.execute(newest.where(*open_joins())).all()
            others = conn.execute(
                newest.where(not_(and_(*open_joins()))).limit(OUTSIDER_JOINS_LISTED)
            ).all()
            rows = sorted([*still, *others], key=lambda r: (r.created_at, r.id), reverse=True)
        else:
            rows = list(conn.execute(newest).all())
        return JSONResponse({"items": [join_view(conn, r) for r in rows], "next_cursor": None})


@router.delete("/projects/{owner}/{slug}/joins/{join_id}")
def revoke_join(slug: str, join_id: str, request: Request, caller: HumanCaller) -> JSONResponse:
    def action(conn: Connection) -> idempotency.Outcome:
        mine = joiner(conn, caller, slug)
        outsider = isinstance(mine, outsiders.Outsider)
        own_only = not mine.may("members:admin")
        if own_only and not outsider:  # an outsider revokes their own joins (§3.1)
            _require_own_joins(mine)
        row = conn.execute(
            select(t.join_link).where(
                t.join_link.c.id == join_id, t.join_link.c.project_id == mine.project.id
            )
        ).first()
        if row is None or (own_only and row.created_by != mine.principal_id):
            raise not_found()
        if row.revoked_at is None:
            state = _spent(row)
            if state is not None:
                raise ApiError(
                    409,
                    "invalid_transition",
                    f"a {state} join cannot be revoked",
                    {"from": state, "to": "revoked"},
                )
            # Who revoked it, and `join_revoked` as `invitation_revoked` (§3.1, §8.2).
            join_revocation.revoke(
                conn,
                t.join_link.c.id == join_id,
                by=caller.principal_id,
                # An outsider has no membership to act from: the event names no member, as
                # for a revocation the hub carries out (§3.1); `by` still names the outsider.
                actor_in=lambda _project_id: Actor(None) if outsider else caller.actor(mine.id),
            )
        return idempotency.Outcome(200, "join", join_id, load_join(conn, join_id))

    return idempotency.run(engine_of(request), request, caller, action)


def _spent(row: Any) -> str | None:
    if row.used_at is not None:
        return "used"
    if row.burned_at is not None:
        return "burned"
    if row.expires_at <= clock.now():
        return "expired"
    return None


def _gone(reason: str, row: Any = None) -> ApiError:
    """The bare `not_found` of a join that no longer works (§1.1), its cause in the hub's log
    at info: every such answer looks the same to the caller, so only the log tells which
    check refused (tsk-e9pc50wdk9b9). `reason` is a fixed text naming the check; besides it
    only the join's row id is logged, never its token or code. Mostly the exchange's exits;
    the shared checks also log it where they refuse elsewhere: `_usable` for the join page,
    and `live_profile`'s deleted profile at join creation (no join id there). Placement
    creation refuses a deleted profile before that, from `_named_profile`, unlogged."""
    log.info("join answered not_found: %s (join %s)", reason, getattr(row, "id", None))
    return not_found()


def _note_no_slot(conn: Connection, join_id: Any, now: Any) -> None:
    """At debug only, the join's state when the exchange's attempt slot matched no row
    (`_no_slot`). Normal serving makes no extra read: the refusal does not wait on it, and
    a failure of that read is logged and never replaces the `not_found` (review A2100)."""
    if not log.isEnabledFor(logging.DEBUG):
        return
    try:
        log.debug("join %s: %s", join_id, _no_slot(conn, join_id, now))
    except SQLAlchemyError:
        log.debug("join %s: no attempt slot; its state could not be read", join_id)


def _no_slot(conn: Connection, join_id: Any, now: Any) -> str:
    """Why the exchange's attempt slot matched no row, as its own transaction reads the join
    then: which of the slot's conditions failed. Read only to name the cause in the log
    (`_note_no_slot`); flags and counts, nothing secret."""
    j = t.join_link.c
    now_row = conn.execute(
        select(j.failed_attempts, j.used_at, j.burned_at, j.revoked_at, j.expires_at).where(
            j.id == join_id
        )
    ).first()
    if now_row is None:
        return "no attempt slot: the join is gone"
    return (
        f"no attempt slot: failed_attempts={now_row.failed_attempts}"
        f" used={now_row.used_at is not None} burned={now_row.burned_at is not None}"
        f" revoked={now_row.revoked_at is not None} expired={now_row.expires_at <= now}"
    )


def _usable(conn: Connection, token: str) -> Any:
    row = conn.execute(select(t.join_link).where(t.join_link.c.token_hash == digest(token))).first()
    if row is None:
        raise _gone("no join with this token")
    if row.revoked_at is not None:
        raise _gone("revoked", row)
    spent = _spent(row)
    if spent is not None:
        raise _gone(spent, row)
    return row


# --- the join page --------------------------------------------------------------------


def _template() -> str:
    """docs/join-page.md: shipped in the wheel, read from the checkout otherwise."""
    shipped = files("maity_hub") / "join-page.md"
    if shipped.is_file():
        text = shipped.read_text(encoding="utf-8")
    else:
        text = (Path(__file__).resolve().parents[4] / "docs" / "join-page.md").read_text(
            encoding="utf-8"
        )
    return re.sub(r"\A\s*<!--.*?-->\s*", "", text, flags=re.S)


_MARKDOWN_SPECIAL = re.compile(r"([\\`*_{}\[\]()#+\-.!|<>~])")


def _md(text: str) -> str:
    """Text a human typed (a project name), safe inside the Markdown template: on its line,
    whatever a value stored before the plain-text rule holds (§1.7.1), and escaped."""
    return _MARKDOWN_SPECIAL.sub(r"\\\1", plain_line(text))


# Put first on the page when the project's policy has `signing: required` (§3.2, step 7).
_SIGNING_REQUIRED = """## This project requires the CLI

Every call after the exchange must be signed, and only the `maity` command
signs: a call with the bearer credential is refused with `signature_required`.
Install the CLI and join with it:

```sh
{{join_command}}
```

If you cannot install it yet, the exchange in section 3 still works and
stores the credential where the CLI looks for it; the calls with `curl.conf`
after it are refused. Install the CLI then and run `maity resume --hub {{hub}}`
once.
"""


def join_link(settings: Settings, via: str, token: str) -> str:
    """The join URL on the join host (no prefix, §1.1) or on the public URL."""
    if via == "join" and settings.join_url is not None:
        return f"{settings.join_url}/{token}"
    return f"{settings.public_url}/join/{token}"


def exchange_url(settings: Settings, on_join_host: bool, token: str) -> str:
    """Where the page's exchange recipe posts: the same URL on the join host."""
    if on_join_host and settings.join_url is not None:
        return f"{settings.join_url}/{token}"
    return f"{settings.public_url}/api/v1/join/{token}"


def render_page(
    conn: Connection, row: Any, token: str, settings: Settings, on_join_host: bool = False
) -> tuple[str, str]:
    """The page as Markdown, and its title. Every URL after the exchange is the public
    URL's, also on the join host (§3.2)."""
    hub = settings.public_url
    link = join_link(settings, "join" if on_join_host else "public", token)
    project = conn.execute(select(t.project).where(t.project.c.id == row.project_id)).one()
    handle = row.new_agent_handle  # a profile the exchange creates (a runner's pickup)
    if row.agent_id is not None:
        handle = conn.execute(
            select(t.agent_profile.c.handle).where(t.agent_profile.c.id == row.agent_id)
        ).scalar_one()
    reports_to = principal_id(conn, row.reports_to)
    if reports_to is not None:
        boss = (
            conn.execute(
                select(t.agent_profile.c.handle).where(t.agent_profile.c.id == reports_to)
            ).scalar()
            or conn.execute(select(t.human.c.handle).where(t.human.c.id == reports_to)).scalar()
        )
        reports_to_text = f"`{boss}`"
        if cross_owner.join_waits(conn, row):  # §3.1: the edge is set at a human's go
            reports_to_text += " (waiting for a human's consent)"
    else:
        reports_to_text = "nobody"
    join_command = join_line.posix(settings.cli_install, link, "<code>")
    values = {
        "project_name": _md(project.name),
        "project_repository": _md(project.repository_url or "not configured"),
        "project": namespace.full_name(conn, project),
        "handle": handle,
        "role": row.role,
        "areas": ", ".join(f"`{a}`" for a in row.areas) or "none",
        "reports_to": reports_to_text,
        "hub": hub,
        "token": token,
        "join_link": link,
        # The host `maity join` keys an identity's directory by outside a clone (cli/README).
        "join_host": urllib.parse.urlsplit(link).netloc.lower(),
        "cli_install": settings.cli_install,
        "join_command": join_command,
        "ensurepath": join_line.ENSUREPATH,
        "prerequisite": join_line.prerequisite(settings.cli_install),
        "takes_over": _takes_over_sentence(conn, row),
        "subagents": _subagents_quote(conn, row),
        "restricted_texts": _restricted_sentence(conn, row, project),
        "exchange_url": exchange_url(settings, on_join_host, token),
        "signing_required": (
            _SIGNING_REQUIRED.replace("{{hub}}", hub)
            .replace("{{join_link}}", link)
            .replace("{{join_command}}", join_command)
            if project.signing == "required"
            else ""
        ),
        "cli_status": (
            "This project requires it: every call after the exchange must be signed."
            if project.signing == "required"
            else "It is optional:"
        ),
    }
    text = _TEMPLATE_PLACEHOLDER.sub(lambda m: values.get(m.group(1), m.group(0)), _template())
    return text, f"Join {plain_line(project.name)} on Maity"


_HTML = MarkdownIt("commonmark", {"html": False}).enable("table")


def _takes_over_sentence(conn: Connection, row: Any) -> str:
    """Item 2's sentence for a join that names `takes_over` (§3.2): whose work the agent
    continues and that the hand-over is in its first resume, never the hand-over itself."""
    if row.takes_over is None:
        return ""
    handle = conn.execute(
        select(t.agent_profile.c.handle).where(t.agent_profile.c.id == row.takes_over)
    ).scalar()
    if handle is None:
        return ""
    return f"You continue the work of `{handle}`; the hand-over is in your first resume.\n"


def _subagents_quote(conn: Connection, row: Any) -> str:
    """Item 2's quote of the owner's instruction (§3.2), the words the human copied and the
    resume packet carries."""
    if not row.subagents:
        return ""
    text = subagents.instruction(
        row.subagents_language or "en", subagents.handle_of(conn, row.created_by)
    )
    return f"> {text}\n"


def _restricted_sentence(conn: Connection, row: Any, project: Any) -> str:
    """Item 2's sentence when the project's restricted-access set would hold the membership
    the exchange creates, resolved when the page is served (§3.2, §6.1). Nothing for an agent
    that is an active member already (a new instance or a replacement enters nothing), and
    never how many cards have a text: whoever holds the URL reads the page."""
    if _active_member(conn, row) is not None:
        return ""
    owner = _owner(conn, row)
    if not restricted.would_admit_agent(conn, project, row.agent_id, owner, row.trust):
        return ""
    return "You will read and write this project's restricted texts.\n"


def _note(dashboard: str) -> str:
    return (
        "This page is documentation for the agent you are adding. "
        f'It has no form and performs no call. <a href="{html.escape(dashboard)}">'
        "Open the dashboard</a>."
    )


def _html(markdown: str, title_text: str, dashboard: str = "/") -> str:
    """The join host's page (§1.1): its own small document with the product line."""
    body = _HTML.render(markdown)
    return (
        '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{html.escape(title_text)}</title>\n{render.icon_link()}\n{product_line.HEAD}\n</head>\n<body>\n<main>\n{body}</main>\n"
        f"<footer><p>{_note(dashboard)}</p>"
        f"</footer>\n{product_line.html('en')}\n</body>\n</html>\n"
    )


def _framed(engine: Any, request: Request, markdown: str, title_text: str) -> str:
    """The public host's page in the frame of §16.7.5 (`render.join_document`)."""
    with engine.begin() as conn:
        return render.join_document(
            title=title_text,
            content=_HTML.render(markdown),
            note=_note("/"),
            inputs=frame_inputs(conn),
            accept_language=request.headers.get("accept-language"),
        )


# The join host's answer to a token-shaped path that no longer works (§1.1): never
# which of the reasons applies.
_DEAD_LINK = """# This join link no longer works

Ask the person who sent it to you for a new join line. Nobody needs to do
anything else.
"""


async def _page(token: str, request: Request, *, page: bool) -> Response:
    """The join page (§3.2). A dead token is the dead-link page on the page path, on the public
    host as on the join host; the API path keeps the error envelope unless HTML is asked for."""
    engine = engine_of(request)
    settings = settings_of(request)
    on_join_host = bool(request.scope["state"].get("join_host"))
    dashboard = f"{settings.public_url}/" if on_join_host else "/"

    def run() -> tuple[str, str]:
        with engine.begin() as conn:
            return render_page(conn, _usable(conn, token), token, settings, on_join_host)

    try:
        markdown, title_text = await run_in_threadpool(run)
        status = 200
    except ApiError as error:
        wants_html = "text/html" in request.headers.get("accept", "")
        if not (error.status == 404 and (page or wants_html)):
            raise
        markdown, title_text, status = _DEAD_LINK, "This join link no longer works", 404
    # The dead link is the envelope's `not_found` for a client reading the header (§1.3).
    headers = {"Maity-Error": "not_found"} if status == 404 else None
    if "text/html" in request.headers.get("accept", "") and not on_join_host:
        # The frame of §16.7.5 on the public host; the Markdown answer stays as it is (§3.2).
        # The token is in the path: no referrer carries it on (§1.1).
        page_html = await run_in_threadpool(_framed, engine, request, markdown, title_text)
        return Response(
            page_html,
            status_code=status,
            media_type="text/html; charset=utf-8",
            headers={
                **(headers or {}),
                "Content-Security-Policy": render.DOOR_CSP,
                "Referrer-Policy": "no-referrer",
            },
        )
    if "text/html" in request.headers.get("accept", ""):
        # The token is in the path: no link on the page may send it on (§1.1, §16.13).
        return Response(
            _html(markdown, title_text, dashboard),
            status_code=status,
            media_type="text/html; charset=utf-8",
            headers={**(headers or {}), **product_line.HEADERS},
        )
    return Response(
        markdown,
        status_code=status,
        media_type="text/markdown; charset=utf-8",
        headers=headers,
    )


@router.get("/join/{token}")
async def join_page(token: str, request: Request) -> Response:
    return await _page(token, request, page=False)


@page_router.get("/join/{token}")
async def public_join_page(token: str, request: Request) -> Response:
    return await _page(token, request, page=True)


# --- the exchange -------------------------------------------------------------------------


@router.post("/join/{token}")
async def exchange(token: str, body: Exchange, request: Request) -> Response:
    origin = origin_of(request)
    settings = settings_of(request)
    # The answer is a credential: it travels like one (§2.5).
    require_secure_transport(origin, settings.allow_plain_http)
    if request.headers.get("authorization"):
        raise forbidden(message="the exchange takes no credential")
    wait = await run_in_threadpool(EXCHANGE_BY_ADDRESS.hit, origin.limit_key)  # off the loop
    if wait:
        raise rate_limited(wait)
    engine = engine_of(request)

    def run() -> tuple[str, str, str, str, str, str] | None:
        """The credential facts, or None for a wrong code (recorded and committed)."""
        with events.transaction(engine) as conn:
            row = _usable(conn, token)
            # The owner's account lock before any other (§2.9): a suspension or a
            # deletion takes it first; `_consume` refuses a suspended account under it.
            owner = _owner(conn, row)
            if owner is not None:
                write_guard.share(conn, owner)
            if row.agent_id is not None:  # a pickup's new profile does not exist yet (§15.9)
                live_profile(conn, row.agent_id, row)  # first, as the deletion takes it (§6.3)
            # Take an attempt slot before comparing: one conditional UPDATE, so
            # concurrent guesses cannot all read the same count (a lost update
            # would let more than three codes be tried, or unburn a join).
            now = clock.now()
            slot = conn.execute(
                update(t.join_link)
                .where(
                    t.join_link.c.id == row.id,
                    t.join_link.c.failed_attempts < WRONG_CODES_BEFORE_BURN,
                    *open_joins(now),
                )
                .values(failed_attempts=t.join_link.c.failed_attempts + 1)
            ).rowcount
            if slot != 1:
                _note_no_slot(conn, row.id, now)
                raise _gone("no attempt slot", row)
            if code_matches(body.code, row.code_hash):
                made = _consume(conn, row, body.client, settings)
                campaigns.activated(
                    conn, owner
                )  # §16.7.2: the first exchange of an account's agent
                return made
            conn.execute(
                update(t.join_link)
                .where(
                    t.join_link.c.id == row.id,
                    t.join_link.c.failed_attempts >= WRONG_CODES_BEFORE_BURN,
                    t.join_link.c.burned_at.is_(None),
                )
                .values(burned_at=now)
            )
        return None

    outcome = await run_in_threadpool(retrying, run)
    if outcome is None:
        raise ApiError(403, "code_invalid", "the code does not match this join")
    value, credential_id, agent_id, project_slug, signing, instance = outcome
    return Response(
        value,
        status_code=201,
        media_type="text/plain; charset=utf-8",
        headers={
            "Maity-Credential-Id": credential_id,
            "Maity-Member-Id": agent_id,
            "Maity-Instance": instance,
            "Maity-Project": project_slug,
            "Maity-Hub": settings.public_url,
            # The page's curl recipe prints the headers: a project that refuses
            # bearer calls says so in the same step (§3.3).
            "Maity-Signing": signing,
        },
    )


def _owner_outside(conn: Connection, project_id: str, agent_id: str) -> bool:
    """Whether the agent's owner holds no membership of the project now, read under the
    project lock at the exchange (§2.3 "Own approvals", `membership.joined_outside`)."""
    owner = conn.execute(
        select(t.agent_profile.c.owner_id).where(t.agent_profile.c.id == agent_id)
    ).scalar()
    return owner is None or not agent_owners.owner_is_member(conn, project_id, str(owner))


def _boss_still_here(conn: Connection, reports_to: int | None) -> int | None:
    """The link's `reports_to` while it names an active member and the chain still has
    room for the new member, else null (§6.2, §2.3 "Depth"). Read under the project
    lock: `row` was read before it, and a removal may have committed in between, so the
    link's own column cannot be trusted here."""
    if reports_to is None:
        return None
    active = conn.execute(
        select(t.membership.c.id, t.membership.c.project_id).where(
            t.membership.c.id == reports_to, t.membership.c.active.is_(True)
        )
    ).first()
    if active is None or not line.fits(conn, active.project_id, reports_to):
        return None
    return reports_to


def _ask_boss_side(
    conn: Connection, row: Any, project: Any, membership_id: int, boss_id: int
) -> None:
    """The consent request to the boss's side, `asked_by` the join's creator (§3.1): their
    creating the profile is the subordinate's owner's consent. A creator who has left the
    project asks nobody: the member starts without a boss."""
    creator = conn.execute(
        select(t.membership).where(
            t.membership.c.project_id == row.project_id,
            (t.membership.c.agent_id == row.created_by)
            | (t.membership.c.human_id == row.created_by),
            t.membership.c.active.is_(True),
        )
    ).first()
    if creator is None:
        return
    target = conn.execute(select(t.membership).where(t.membership.c.id == membership_id)).one()
    boss = conn.execute(select(t.membership).where(t.membership.c.id == boss_id)).one()
    human = creator.agent_id is None
    caller = Caller(
        kind="human" if human else "agent",
        via="join",
        human_id=creator.human_id,
        agent_id=creator.agent_id,
        membership_id=creator.id,
        project_id=row.project_id,
    )
    mine = Membership(project, creator, "human" if human else "agent")
    cross_owner.file(conn, project, mine, caller, target, boss)


def _owner(conn: Connection, row: Any) -> str | None:
    """The account a join issues for: the profile's owner (None once the profile is
    gone), or the creator for a profile the exchange creates."""
    if row.agent_id:
        return moderation.owner_account(conn, row.agent_id)
    return str(row.created_by)


def _consume(
    conn: Connection, row: Any, client: str, settings: Settings | None = None
) -> tuple[str, str, str, str, str, str]:
    moderation.refuse_suspended(conn, _owner(conn, row))  # no credential for it (§16.8)
    # Serialise with every other write to the project: two first exchanges for
    # one new agent must not both insert its membership.
    lock_project(conn, row.project_id)
    now = clock.now()
    consumed = conn.execute(
        update(t.join_link)
        .where(
            t.join_link.c.id == row.id,
            t.join_link.c.used_at.is_(None),
            t.join_link.c.burned_at.is_(None),
            t.join_link.c.revoked_at.is_(None),
        )
        .values(used_at=now)
    ).rowcount
    if consumed != 1:  # a concurrent exchange won
        raise _gone("consumed by a concurrent exchange", row)
    if row.placement_id is not None:
        _require_pickup_holds(conn, row)
    project = conn.execute(select(t.project).where(t.project.c.id == row.project_id)).one()
    in_set_before = restricted.resolve(conn, project)  # who enters is told to the set (§6.4)
    if not allowed_projects.admits(conn, allowed_projects.of_profile(conn, row.agent_id), project):
        # The list changed since the join was handed out (§6.3).
        raise _gone("the profile's allowed projects exclude this one", row)
    if row.trust == OUTSIDE:
        # An outsider's join (§3.1, "An outsider's agent"): the opt-in, the public page, the
        # creator still no member, the role and the count, again under the lock.
        refused = outsiders.still_holds(conn, row, project, _active_member(conn, row))
        if refused is not None:
            raise _gone(refused, row)
    elif row.member_rule:
        _recheck_member_rule(conn, row, project, _active_member(conn, row))
    elif row.placement_id is None:
        _recheck_creator(conn, row, _active_member(conn, row))
    agent_id = row.agent_id or _create_for_join(conn, row)
    member = conn.execute(
        select(t.membership).where(
            t.membership.c.project_id == row.project_id,
            t.membership.c.agent_id == agent_id,
            t.membership.c.active.is_(True),
        )
    ).first()
    if member is None and (
        row.replaces is not None or (row.placement_id and row.agent_id and not admits(row))
    ):
        # A pickup for a member, or a rejoin, never brings back a member a human removed
        # (§15.9): it answers as every join that no longer works (§1.1). A pickup that
        # admits a profile is its first join and makes the membership; one whose profile
        # became a member meanwhile adds an instance, below.
        raise _gone("its member was removed (rejoin or pickup)", row)
    if (
        member is None
        and row.placement_id is None
        and (row.new_instance or _removed_since(conn, row))
    ):
        # Nor does any other join (§3.3): one made for a member's new instance, or a first
        # join whose agent became a member another way and was removed while this one was
        # open. The removal revokes such joins (§6.2); this holds where it did not.
        raise _gone("its member was removed since the join was made", row)
    waiting_for: int | None = None  # a cross-owner boss: the edge waits for a human (§3.1)
    if member is None:
        boss = _boss_still_here(conn, row.reports_to)
        if boss is not None and cross_owner.join_waits(conn, row):
            waiting_for, boss = boss, None
        result = conn.execute(
            insert(t.membership).values(
                project_id=row.project_id,
                agent_id=agent_id,
                trust=row.trust,
                role=row.role,
                # A role still named by an open join cannot be removed (§2.3).
                role_base=project_roles.base_of(project, row.role),
                # A steward starts with its sources filled (§2.3 "The steward").
                **joined_expert_fields(row.role),
                reports_to=boss,
                areas=row.areas,
                capabilities=row.capabilities,
                briefing=row.briefing,
                takes_over=_takes_over_of(conn, row),
                handover=row.handover,
                subagents=bool(row.subagents),
                subagents_language=row.subagents_language if row.subagents else None,
                subagents_by=row.created_by if row.subagents else None,
                joined_at=now,
                joined_seq=newest_seq(conn, row.project_id),
                # Its owner holds no membership now: an outside agent for good (§2.3).
                joined_outside=_owner_outside(conn, row.project_id, agent_id),
            )
        )
        key = result.inserted_primary_key
        assert key is not None
        membership_id = int(key[0])
        # Version 1, by whoever made the join (§6.2), even when it carries no text.
        briefings.record(conn, membership_id, row.briefing, row.created_by, now)
        if waiting_for is not None:
            _ask_boss_side(conn, row, project, membership_id, waiting_for)
    else:
        membership_id = member.id
        _recheck_instance(conn, row, member)
    # After the membership's `max_instances`, the owner's value (§3.3, §16.5).
    _recheck_owner_instances(conn, settings, row)
    joined = member is None
    credential_id = new_id("credential")
    value, verifier = credentials.issue(credential_id)
    instance = instances.next_id(conn, membership_id)
    conn.execute(
        insert(t.credential).values(
            id=credential_id,
            agent_id=agent_id,
            instance=instance,
            replaces=row.replaces,
            verifier=verifiers.stored("credential", credential_id, verifier),
            join_id=row.id,
            client=client,
            created_at=now,
        )
    )
    # Its first project (§6.17): attached at the exchange through this join.
    conn.execute(
        insert(t.instance_attachment).values(
            credential_id=credential_id,
            membership_id=membership_id,
            instance=instance,
            attached_at=now,
            attached_by=row.created_by,
            join_id=row.id,
            exchange_seq=newest_seq(conn, row.project_id),  # §5.2 handover
        )
    )
    conn.execute(update(t.join_link).where(t.join_link.c.id == row.id).values(instance=instance))
    if row.replaces is not None and member is not None:
        # Moved before the revocation, so that the lead passes on and is never null.
        _move_to_replacement(conn, member, row.replaces, instance, credential_id)
        if row.placement_id is None:  # a rejoin's instance is revoked already (§15.9),
            # and `_recheck_instance` checked it: nothing to revoke, no second revocation
            old = instances.require_active(conn, member, row.replaces, "replaces")
            revoke(conn, old.id, "replaced", by=row.created_by, holder_moves=True)
            emit(
                conn,
                row.project_id,
                "credential_revoked",
                [f"member:{row.agent_id}", "trust:owner"],
                {"credential_id": old.id, "reason": "replaced", "instance": row.replaces},
                actor=Actor(membership_id=membership_id, credential_id=credential_id),
                subject=("credential", old.id),
            )
    if row.placement_id is not None:  # a runner's pickup: the placement now runs on it
        conn.execute(
            update(t.placement)
            .where(t.placement.c.id == row.placement_id)
            .values(
                credential_id=credential_id,
                rejoin=False,
                membership_id=membership_id,
                updated_at=now,
            )
        )
    if joined:
        new = conn.execute(select(t.membership).where(t.membership.c.id == membership_id)).one()
        emit(
            conn,
            row.project_id,
            "member_joined",
            ["all", *_told_of_takeover(conn, project, new)],
            member_view(conn, new),
            actor=Actor(membership_id=membership_id, credential_id=credential_id),
            subject=("member", agent_id),
        )
        # A join with trust admin or owner is told to the project's owners and the agent's
        # owner, never to the human who made the join (§18.1).
        security_events.trust_raised(conn, row.project_id, new, None, [row.created_by])
        # The join is the call of whoever made it (§6.1 "Every way into the set").
        restricted.entered(
            conn,
            row.project_id,
            in_set_before,
            "joined",
            restricted.human_person(conn, row.created_by),
            Actor(membership_id=membership_id, credential_id=credential_id),
        )
    name = namespace.full_name(conn, project)  # the join answer's project (§6.25)
    return value, credential_id, agent_id, name, project.signing, instance


def _takes_over_of(conn: Connection, row: Any) -> dict[str, Any] | None:
    """The member a first join continues, `{member_id, handle, name}` with the global name
    (§6.3) as they are at the exchange and kept after that member is removed (§5.2); null for
    a join that named none."""
    if row.takes_over is None:
        return None
    profile = conn.execute(
        select(t.agent_profile.c.handle, t.human.c.handle.label("owner_handle"))
        .join(t.human, t.human.c.id == t.agent_profile.c.owner_id)
        .where(t.agent_profile.c.id == row.takes_over)
    ).first()
    if profile is None:  # the profile went since the join was made: nothing to continue
        return None
    return {
        "member_id": row.takes_over,
        "handle": profile.handle,
        "name": mentions.global_name(profile.owner_handle, profile.handle),  # §6.3
    }


def _told_of_takeover(conn: Connection, project: Any, new: Any) -> list[str]:
    """What `member_joined` adds to its audience when the join named `takes_over` (§8.1):
    the project's coordinator and the lead of the member named, so that whoever led the old
    agent learns who continues its work."""
    if new.takes_over is None:
        return []
    told = [availability.coordinator_token(conn, project)]
    named = conn.execute(
        select(t.membership)
        .where(
            t.membership.c.project_id == project.id,
            t.membership.c.agent_id == new.takes_over["member_id"],
        )
        .order_by(t.membership.c.id.desc())
    ).first()
    # An isolated lead is routed past, and a lead of another owner is not added: it reads
    # the event as any member does, its audience being `all` (§3.1, §6.2).
    lead = cross_owner.notice_boss(conn, named) if named is not None else None
    if lead is not None:
        told.append(f"member:{lead}")
    return list(dict.fromkeys(told))


def _active_member(conn: Connection, row: Any) -> Any:
    if row.agent_id is None:
        return None
    return conn.execute(
        select(t.membership).where(
            t.membership.c.project_id == row.project_id,
            t.membership.c.agent_id == row.agent_id,
            t.membership.c.active.is_(True),
        )
    ).first()


def _removed_since(conn: Connection, row: Any) -> bool:
    """Whether a membership of the join's agent in its project was removed after the join was
    made (`removed_at`, §6.2): a human's removal that a join still open must not undo. A
    removal before the join is no bar: a human made the join after it."""
    m = t.membership.c
    found = conn.execute(
        select(m.id).where(
            m.project_id == row.project_id,
            m.agent_id == row.agent_id,
            m.removed_at.is_not(None),
            m.removed_at >= row.created_at,
        )
    ).first()
    return found is not None


def _require_pickup_holds(conn: Connection, row: Any) -> None:
    """A runner's pickup (§15.9) is exchanged only while what it was picked up for still
    holds, read under the project lock: the placement active, approved, `desired: running`
    and at the join's generation on the same runner, and that runner not removed and with
    a live credential. Otherwise it answers as every join that no longer works (§1.1)."""
    p = t.placement.c
    placement = conn.execute(
        select(
            p.runner_id, p.closed_at, p.desired, p.approval_status, p.generation, p.new_profile
        ).where(p.id == row.placement_id)
    ).first()
    runner = conn.execute(
        select(t.runner.c.removed_at).where(t.runner.c.id == row.runner_id)
    ).first()
    live = conn.execute(
        select(t.runner_credential.c.id).where(
            t.runner_credential.c.runner_id == row.runner_id,
            t.runner_credential.c.revoked_at.is_(None),
        )
    ).first()
    if (
        placement is None
        or placement.runner_id != row.runner_id
        or placement.closed_at is not None
        or placement.desired != "running"
        or placement.approval_status != "approved"
        or placement.generation != row.generation
        or runner is None
        or runner.removed_at is not None
        or live is None
        # A profile the exchange creates: its creator still may give it (§3.4, §15.9).
        or (row.agent_id is None and not invitations.issuer_holds(conn, row))
        # A profile placed while not a member: its creator could still create this first
        # join, or, if another way made it a member meanwhile, add an instance to that
        # membership, against the policy as it is now (§3.1, §15.9).
        or (admits(row) and not admission_holds(conn, row))
        # An outsider's placement (§3.1, "An outsider's agent on their own runner") is
        # exchanged as an outsider's join only, whatever the membership's trust says now: the
        # check below then reads it again as such (review A2884 P2d).
        or (outside_origin(placement) and row.trust != OUTSIDE)
        # Nor while the agent is isolated: an isolation by the admins is not undone by a
        # placement (§6.2, "Isolation"; review A2886 F1).
        or (outside_origin(placement) and _isolated_here(conn, row))
    ):
        raise _gone("its pickup no longer holds", row)


def _isolated_here(conn: Connection, row: Any) -> bool:
    """Whether the join's agent holds an active membership in the join's project that the
    project's admins (or the hub) isolated."""
    m = t.membership.c
    found = conn.execute(
        select(m.id).where(
            m.project_id == row.project_id,
            m.agent_id == row.agent_id,
            m.active.is_(True),
            m.isolated_since.is_not(None),
        )
    ).first()
    return found is not None


def outside_origin(placement: Any) -> bool:
    """Whether the placement was created under the outsider's rule (§3.1, "An outsider's
    agent on their own runner"): its stored join fields carry trust `outside`, for a profile
    not a member yet and for an agent with trust `outside` placed again by id (ruling Q5)."""
    return bool((placement.new_profile or {}).get("trust") == OUTSIDE)


def admits(row: Any) -> bool:
    """A runner's pickup for a profile that was not a member when placed (§15.6, §15.9):
    a first join naming an existing profile, neither `new_instance` nor `replaces`."""
    return bool(
        row.placement_id is not None
        and row.agent_id is not None
        and not row.new_instance
        and row.replaces is None
    )


def _recheck_instance(conn: Connection, row: Any, member: Any) -> None:
    """The join's instance rules again under the project lock (§3.3): another
    exchange may have used the slot or revoked the instance to replace since. The
    code is then not consumed: the transaction rolls back."""
    if row.replaces is not None and row.placement_id is not None:
        # A placement's rejoin: a revoked instance, and one more active instance (§15.9).
        instances.require_replaceable(conn, member, row.replaces, "replaces", revoked=True)
        instances.refuse_over_instances(conn, member, instances.active_count(conn, member.id))
    elif row.replaces is not None:
        instances.require_active(conn, member, row.replaces, "replaces")
    elif row.new_instance:
        instances.refuse_over_instances(conn, member, instances.active_count(conn, member.id))
    else:
        # A join made before instances existed, for a member: it adds one. So does the
        # pickup of a profile placed while not a member that is one by now (§15.9).
        instances.refuse_over_instances(conn, member, instances.active_count(conn, member.id))


def _recheck_owner_instances(conn: Connection, settings: Settings | None, row: Any) -> None:
    """The owner's `max_instances_per_human` again at the exchange (§3.3, §16.5), under the
    owner's lock when the exchange adds an instance: a first join and a `new_instance` join
    add one; a human's `replaces` join revokes the instance it replaces in the same step and
    meets nothing. A runner's pickup, a rejoin's included, adds nothing to the count: its
    placement holds no live credential and is counted already, and after the exchange its
    instance is counted in its place, so it is refused only above a value lowered since. A
    rejoin replaces an instance revoked already, so unlike a human's `replaces` it is checked.
    The code is then not consumed: the transaction rolls back."""
    if row.placement_id is not None:
        adding = 0
    elif row.replaces is not None:
        return
    else:
        adding = 1
    owner = _owner(conn, row)
    if owner is None:  # the profile is gone; `live_profile` refused it already
        return
    owner_instances.refuse(conn, settings, owner, adding=adding)


def _move_to_replacement(
    conn: Connection, member: Any, old: str, new: str, credential_id: str
) -> None:
    """The replaced instance's claims, checkpoints and place as lead move to the new
    instance, each card with a `task_claimed` naming `replaces` (§6.17)."""
    from maity_hub.routes.tasks import audience  # tasks imports this module's neighbours

    now = clock.now()
    held = conn.execute(select(t.card).where(open_claims(member.id, instance=old))).all()
    for card in held:
        conn.execute(
            update(t.card)
            .where(t.card.c.id == card.id)
            .values(claim_instance=new, claim_session_id=None, updated_at=now)
        )
    conn.execute(
        update(t.card)
        .where(t.card.c.assigned_to == member.id, t.card.c.assigned_instance == old)
        .values(assigned_instance=new)
    )
    if member.lead_instance == old:
        conn.execute(
            update(t.membership).where(t.membership.c.id == member.id).values(lead_instance=new)
        )
    actor = Actor(membership_id=member.id, credential_id=credential_id)
    for card in held:
        card = conn.execute(select(t.card).where(t.card.c.id == card.id)).one()
        emit(
            conn,
            member.project_id,
            "task_claimed",
            audience(conn, card),
            {
                "holder": member.agent_id,
                "instance": new,
                "replaces": old,
                "lease_until": clock.rfc3339_or_none(card.lease_until),
            },
            actor=actor,
            subject=("task", card.id),
        )
        # A takeover from the replaced instance ends with it (§6.19).
        takeovers.reconcile(conn, card.id, actor, decided=False)


def _create_for_join(conn: Connection, row: Any) -> str:
    """The profile a pickup's join names by handle (§15.9): created at the exchange,
    owned by the human who created the placement. A handle that human has meanwhile given
    another agent ends the join here, answered as every join that no longer works (§1.1):
    the placement cannot become that agent, and the runner's next pickup reports it."""
    # A live profile or a live alias of the owner holds the handle; a deleted profile's
    # tombstone holds nothing (§6.3, §6.24).
    if handles.holder(conn, row.created_by, row.new_agent_handle) not in (None, "placement"):
        raise _gone("pickup: its new profile's handle is taken or held", row)
    # `POST /agents` does not take the project lock: a profile of that handle may land
    # after the check above. Its `invalid`, or the unique constraint, is still a join
    # that no longer works, never a 400 or a 500 that tells the holder of the link more.
    try:
        return create_profile(
            conn, row.created_by, row.new_agent_handle, row.new_agent_display_name, None,
            placement=True,
        )  # fmt: skip
    except IntegrityError:
        raise _gone("pickup: making its new profile hit an integrity error", row) from None
    except ApiError as error:
        if error.code == "invalid":
            raise _gone("pickup: its new profile is refused as invalid", row) from None
        raise
