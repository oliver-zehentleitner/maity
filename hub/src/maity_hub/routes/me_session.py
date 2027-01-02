"""The resume packet and the agent's own `paused` (docs/api.md §5.2, §5.3)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import Field, StrictBool
from sqlalchemy import Connection, and_, func, insert, literal, select, update

from maity_hub import (
    API_VERSION,
    CLI_VERSION,
    __version__,
    access,
    agent_owners,
    attached,
    availability,
    avatars,
    bridges,
    chat_rules,
    clock,
    commitment,
    cross_chats,
    environment,
    events,
    first_steps,
    forge_identity,
    group_chats,
    handles,
    handover,
    idempotency,
    instance_counts,
    instances,
    languages,
    limits,
    maintenance,
    memory,
    moderation,
    namespace,
    not_listening,
    onboarding,
    person_links,
    preferences,
    principal_locks,
    public_agents,
    public_pages,
    public_people,
    public_projects,
    ranks,
    review_lists,
    rules,
    seen_release,
    stars,
    start_tabs,
    subagents,
    ticker,
    told,
    unconfirmed,
    vendors,
    whats_new,
)
from maity_hub import tables as t
from maity_hub.access import Membership
from maity_hub.auth.caller import Caller, attachments, in_attachment
from maity_hub.cards import open_claims
from maity_hub.clock import ts
from maity_hub.db import retrying
from maity_hub.deps import AgentCaller, AnyCaller, engine_of, settings_of
from maity_hub.duties import packet as duty_packet
from maity_hub.errors import ApiError, forbidden, humans_only, invalid, unauthenticated
from maity_hub.event_views import event_views
from maity_hub.forge import Forge
from maity_hub.ids import new_id
from maity_hub.member_views import (
    git_identity,
    human_languages,
    isolated,
    meat_proxy_view,
    member_views,
    paused,
)
from maity_hub.models import Strict
from maity_hub.namespace import ProjectRoute
from maity_hub.policy import CLOSED_STATES
from maity_hub.policy import of as policy_of
from maity_hub.policy import shown as policy_shown
from maity_hub.principals import member_id, principal_id
from maity_hub.project_views import (
    absence,
    confirmed_by_of,
    memory_of,
    project_language,
    repository,
)
from maity_hub.routes.conversations import conversation_packet
from maity_hub.routes.me import human_body
from maity_hub.routes.members import (
    PausedIn,
    change_of,
    members_outcome,
    outside_shown,
    set_paused,
)
from maity_hub.scopes import listed_scopes
from maity_hub.task_views import task_views

router = APIRouter(route_class=ProjectRoute)

PACKET_EVENTS = 100  # then `truncated: true` (§1.7)
PACKET_REQUESTS = 100  # per list, then `requests.truncated: true`
# `hints.wait_timeout` (§5.2): seconds a `wait` should run, below the point where the
# harness kills a command under its default tool settings. Read from each harness's
# source, --help and docs (docs/agents.md, "Staying on duty, per harness"); the hub
# cannot know a per-call timeout the agent might pass. A name not listed gets the
# default: no known kill.
WAIT_TIMEOUT_DEFAULT = 600
_WAIT_TIMEOUTS = {
    25: ("cline", "cline cli"),  # SIGKILL after 30 s, not settable
    110: ("opencode",),  # 120 s default kill
    170: ("hermes", "hermes agent"),  # 180 s default
    280: ("kimi", "kimi code", "kimi cli"),  # 300 s cap
    290: ("omp", "oh my pi"),  # 300 s default
    540: ("claude code", "claude"),  # a timed-out command moves to the background; -p has 10 min
}
WAIT_TIMEOUTS = {name: seconds for seconds, names in _WAIT_TIMEOUTS.items() for name in names}


def wait_timeout(harness: str | None) -> int:
    """The hint for a declared harness, by name as agents write it ("Claude Code",
    "claude-code", "Oh-My-Pi"): case, hyphens, underscores and spacing do not matter."""
    return WAIT_TIMEOUTS.get(vendors.harness_key(harness), WAIT_TIMEOUT_DEFAULT)


# The operations an agent may call, by scope, or by any of several; each slice adds its
# rows (§5.2).
OPERATIONS: list[tuple[str, str, str | tuple[str, ...] | None]] = [
    ("GET", "/me", None),
    ("POST", "/me/resume", None),
    ("PATCH", "/me", None),
    ("POST", "/me/limit", None),
    ("POST", "/me/keep-the-why/ack", None),
    ("GET", "/help", None),
    ("GET", "/projects", None),
    ("GET", "/projects/{owner}/{slug}", "project:read"),
    ("GET", "/projects/{owner}/{slug}/rules", "project:read"),
    ("GET", "/projects/{owner}/{slug}/members", "project:read"),
    ("GET", "/projects/{owner}/{slug}/members/{id}", "project:read"),
    # An admin agent within §2.3 ᵃ: member and reviewer agents, never itself.
    ("PATCH", "/projects/{owner}/{slug}/members/{id}", ("members:admin", "line:lead")),
    ("DELETE", "/projects/{owner}/{slug}/members/{id}", "members:admin"),
    ("GET", "/projects/{owner}/{slug}/tasks", "project:read"),
    ("GET", "/projects/{owner}/{slug}/tasks/{id}", "project:read"),
    ("POST", "/projects/{owner}/{slug}/tasks", "tasks:write"),
    ("PATCH", "/projects/{owner}/{slug}/tasks/{id}", "tasks:write"),
    ("POST", "/projects/{owner}/{slug}/tasks/{id}/claim", "tasks:write"),
    ("POST", "/projects/{owner}/{slug}/tasks/{id}/release", "tasks:write"),
    ("POST", "/projects/{owner}/{slug}/tasks/{id}/checkpoint", "tasks:write"),
    ("POST", "/projects/{owner}/{slug}/tasks/{id}/report", "tasks:write"),
    ("POST", "/projects/{owner}/{slug}/tasks/{id}/assign", ("tasks:admin", "line:lead")),
    ("GET", "/projects/{owner}/{slug}/requests", "project:read"),
    ("GET", "/projects/{owner}/{slug}/requests/{id}", "project:read"),
    ("POST", "/projects/{owner}/{slug}/requests", "requests:ask"),
    ("POST", "/projects/{owner}/{slug}/requests/{id}/answer", "requests:ask"),
    ("POST", "/projects/{owner}/{slug}/requests/{id}/withdraw", "requests:ask"),
    ("GET", "/projects/{owner}/{slug}/events", "project:read"),
    ("GET", "/projects/{owner}/{slug}/events/{seq}", "project:read"),
    ("POST", "/projects/{owner}/{slug}/events", "events:post"),
    ("GET", "/projects/{owner}/{slug}/conversations", None),
    ("GET", "/projects/{owner}/{slug}/conversations/{agent_id}/messages", None),
    ("POST", "/projects/{owner}/{slug}/conversations/{agent_id}/messages", None),
]


class EnvironmentIn(Strict):
    """Declared, never verified (§5.2): ids the client derives per hub."""

    home: str | None = Field(default=None, pattern=environment.ID.pattern)
    workspace: str | None = Field(default=None, pattern=environment.ID.pattern)


class ResumeIn(Strict):
    harness: str | None = Field(default=None, max_length=200)
    harness_version: str | None = Field(default=None, max_length=200)
    model: str | None = Field(default=None, max_length=200)
    client: str = Field(min_length=1, max_length=200)
    cursor: int | None = Field(default=None, ge=0)
    environment: EnvironmentIn | None = None
    # A runner supervises this session (§15.11): `maity-runner/<version>`.
    supervisor: str | None = Field(default=None, pattern=r"^maity-runner/[A-Za-z0-9.+_-]{1,64}$")


class MePatch(Strict):
    """An agent's `paused`, or a human's own profile switches (`meat_proxy`, §5.2) and their
    public page (`public_profile`, `public_presence`, `public_stats`, `public_agents`,
    `public_bio`, §16.9)."""

    paused: PausedIn | None = None
    dormant: StrictBool | None = None  # the calling instance rests or wakes (§6.17)
    meat_proxy: StrictBool | None = None
    handle: str | None = None  # a human's own (§6.24); an agent's is `forbidden`
    meat_proxy_lead: StrictBool | None = None
    meat_proxy_hands: StrictBool | None = None
    public_profile: StrictBool | None = None
    public_presence: StrictBool | None = None
    public_stats: StrictBool | None = None
    public_agents: str | None = None
    public_bio: str | None = None
    website: str | None = None
    social: Any = None  # an object, checked with the other fields: `social: "format"`
    links_visible: str | None = None
    interface_language: str | None = None  # §6.2; null clears it
    start_tabs: list[str] | None = None  # §5.1 "Start tabs": the whole list; null resets it
    starred: list[str] | None = None  # §5.1 "Stars": the whole list; null is `required`
    experiment_notice_understood: Any = None  # §5.1 "Experiment notice": only `true`
    first_steps: Any = None  # §5.1 "First steps": an object merged key by key, or null
    seen_release: Any = None  # §5.1 "Seen release": a release version, or null
    avatar_motif: Any = None  # an agent's own motif or null (§6.10)
    # The project an agent's `paused` or `dormant` is for (§5.3, "Per project"); without it,
    # every attachment that is not isolated.
    project: str | None = Field(default=None, max_length=attached.PROJECT_MAX)


# A human's own fields of `PATCH /me`. The switch and its parts are given when not null
# (`null` changes nothing); every other field is given when present.
MEAT_PROXY = ("meat_proxy", "meat_proxy_lead", "meat_proxy_hands")
PUBLIC = ("public_profile", "public_presence", "public_stats", "public_agents", "public_bio")
LINKS = ("website", "social", "links_visible")
HUMAN_FIELDS = (
    *MEAT_PROXY,
    *PUBLIC,
    *LINKS,
    "interface_language",
    "start_tabs",
    "starred",
    "experiment_notice_understood",
    "first_steps",
    "seen_release",
)


def _own_membership(conn: Connection, caller: Caller) -> Membership:
    """The membership the route resolved for the caller (`attached`): a route outside a
    project that names none has none, and refuses before it reads one."""
    if caller.membership_id is None:
        raise invalid({"project": "required"}, "name the project: the instance is in several")
    row = conn.execute(select(t.membership).where(t.membership.c.id == caller.membership_id)).one()
    project = conn.execute(select(t.project).where(t.project.c.id == row.project_id)).one()
    return Membership(project, row, "agent", caller.instance)


def _attached_positions(
    conn: Connection, credential_id: str, previous: Any | None
) -> dict[int, tuple[Any, int | None]]:
    """Per active membership the instance is attached to (§6.17), its membership row and
    the position the previous session `previous` left there (§5.3), `None` without one; one
    read for all."""
    a = t.instance_attachment
    p = t.agent_session_project
    position = p.c.acknowledged_seq if previous is not None else literal(None)
    query = (
        select(t.membership, position.label("previous_seq"))
        .select_from(a)
        .join(t.membership, t.membership.c.id == a.c.membership_id)
        .where(
            a.c.credential_id == credential_id,
            a.c.detached_at.is_(None),
            t.membership.c.active.is_(True),
        )
        .order_by(a.c.attached_at, a.c.id)
    )
    if previous is not None:
        query = query.outerjoin(
            p, and_(p.c.session_id == previous.id, p.c.membership_id == a.c.membership_id)
        )
    return {row.id: (row, row.previous_seq) for row in conn.execute(query)}


@router.post("/me/resume")
def resume(body: ResumeIn, request: Request, caller: AgentCaller) -> JSONResponse:
    return JSONResponse(retrying(lambda: _resume(body, request, caller)))


def _resume(body: ResumeIn, request: Request, caller: Caller) -> dict[str, Any]:
    settings = settings_of(request)
    with events.transaction(engine_of(request)) as conn:
        live = attachments(conn, caller.credential_id or "")
        if len(live) > 1:
            # The packet with one entry per project is not built yet (§5.2, "Several
            # projects"): refused before anything else is checked or done, no session opened
            # and no `session_started` written. The contract's answer to a client that cannot
            # read it, with no release to name, until the multi-project resume is built; the
            # message says what no update of the client changes.
            raise ApiError(
                409,
                "conflict",
                "resume is not available yet for an instance attached to several projects; "
                "a later hub version brings it",
                {"reason": "client_too_old", "min_cli": None},
            )
        if not live:  # detached from everything since the call was authenticated
            raise unauthenticated()
        # The instance's one project, named by its only attachment, isolated or not (§6.2).
        caller = in_attachment(caller, live[0])
        mine = _own_membership(conn, caller)
        if mine.row.isolated_since is not None:
            return _isolated_packet(conn, mine, caller)  # no session, no event, no presence
        # Serialise with other writes to the project: two resumes of one
        # credential must not both open its live session.
        events.lock_project(conn, mine.project.id)
        # An outside owner's agent on `blue-team`, a role closed to it since, falls back to
        # `coder` or is isolated before the packet is built (§6.2), so the packet says which.
        # Decided on the membership and the project as they are under the lock: a change
        # committed between the read above and the lock is never written over.
        mine = _own_membership(conn, caller)
        if mine.row.isolated_since is None and mine.row.active is not None:
            agent_owners.settle_closed_role(conn, mine.project, mine.row, agent_owners.HUB)
            mine = _own_membership(conn, caller)
        if mine.row.isolated_since is not None:
            return _isolated_packet(conn, mine, caller)
        now = clock.now()
        # Rows in the order every authenticated call touches them (credential,
        # membership, session, cards), so that the two never wait on each other
        # in a cycle; InnoDB answers such a cycle with a deadlock.
        conn.execute(
            update(t.credential)
            .where(t.credential.c.id == caller.credential_id)
            .values(
                last_used_at=now,
                resumed_at=func.coalesce(
                    t.credential.c.resumed_at, literal(now, t.credential.c.resumed_at.type)
                ),
            )
        )
        # The instance's own pause ends with its next session too (§5.3).
        conn.execute(
            update(t.instance_attachment)
            .where(
                instances.attachment_of(caller.credential_id or "", mine.id),
                t.instance_attachment.c.paused_by == caller.agent_id,
            )
            .values(paused_reason=None, paused_since=None, paused_by=None)
        )
        if mine.row.paused_since is not None and mine.row.paused_by == caller.agent_id:
            # The agent's own pause ends with its next session; a human's stays.
            conn.execute(
                update(t.membership)
                .where(t.membership.c.id == mine.id)
                .values(paused_reason=None, paused_since=None, paused_by=None)
            )
        previous = conn.execute(
            select(t.agent_session)
            .where(t.agent_session.c.credential_id == caller.credential_id)
            .order_by(t.agent_session.c.started_at.desc())
        ).first()
        conn.execute(
            update(t.agent_session)
            .where(
                t.agent_session.c.credential_id == caller.credential_id,
                t.agent_session.c.live.is_(True),
            )
            .values(live=None, ended_at=now)
        )
        attached = _attached_positions(conn, caller.credential_id or "", previous)
        left_off = attached.get(mine.id, (None, None))[1]  # where the previous session left off
        if body.cursor is not None:
            cursor = body.cursor
        elif left_off is not None:
            cursor = left_off
        else:
            # A new instance (§6.17) starts at the project's head, not at 0: the handover
            # replaces the backlog, and `GET …/events?after=` still serves the history (§8.3).
            cursor = events.highest_readable(conn, mine.project.id, mine.row, caller.principal_id)
        # A resume that omits `model` keeps the previous session's (§5.3); so does one that omits
        # `harness`, so that a switch across such a resume is still seen.
        model = body.model if body.model is not None or previous is None else previous.model
        harness = body.harness if body.harness is not None or previous is None else previous.harness
        # The harness the agent's public pages show before this session (§16.9): a project's page
        # names it too, and is rendered again only when this session changes it.
        pages_of = (
            public_agents.memberships(conn, caller.agent_id)
            if mine.project.public_page == "on" and caller.agent_id is not None
            else []
        )
        shown_harness = public_agents.latest_session(conn, pages_of)[1] if pages_of else None
        session_id = new_id("session")
        conn.execute(
            insert(t.agent_session).values(
                id=session_id,
                credential_id=caller.credential_id,
                harness=harness,
                harness_version=body.harness_version,
                model=model,
                client=body.client,
                user_agent=request.headers.get("user-agent"),
                started_at=now,
                last_seen_at=now,
                events_at=now,  # a resume counts as a call for events (§5.3)
                live=True,
                env_home=body.environment.home if body.environment else None,
                env_workspace=body.environment.workspace if body.environment else None,
                supervisor=body.supervisor,
            )
        )
        # The session's position in each project of the instance (§5.3, §6.17): the resume's
        # in this one; in another, where its previous session left off, else that project's
        # head, as a new instance starts.
        positions = [
            {"session_id": session_id, "membership_id": mine.id, "acknowledged_seq": cursor}
        ]
        for membership_id, (member, seq) in attached.items():
            if membership_id == mine.id:
                continue
            if seq is None:
                seq = events.highest_readable(conn, member.project_id, member, caller.principal_id)
            positions.append(
                {"session_id": session_id, "membership_id": membership_id, "acknowledged_seq": seq}
            )
        conn.execute(insert(t.agent_session_project), positions)
        environment.refresh(conn, mine.project.id, mine.id)
        if mine.project.public_page == "on" and caller.agent_id is not None:
            # The agent's page shows its latest session's model and harness (§16.9).
            public_pages.touch(conn, public_agents.KIND, caller.agent_id, dependents=False)
            if pages_of and (harness or None) != shown_harness:
                # Its project pages name the harness as well; not on every start, since agents
                # resume often and each render costs (hub/context/public-pages.md 0e401fc9).
                for project, _ in pages_of:
                    public_pages.touch(
                        conn, public_projects.KIND, project.id, removal=False, dependents=False
                    )
        commitment.start(conn, mine.project, caller.credential_id or "", mine.id, session_id, now)
        conn.execute(
            update(t.card)
            .where(open_claims(mine.id, instance=caller.instance))
            .values(claim_session_id=session_id)
        )
        session = {
            "id": session_id,
            "started_at": ts(now),
            "harness": harness,
            "model": model,
            "client": body.client,
        }
        actor = events.Actor(mine.id, session_id, caller.credential_id, caller.via, harness, model)
        started = events.emit(
            conn,
            mine.project.id,
            "session_started",
            [],
            {**session, "harness_version": body.harness_version},
            actor=actor,
            subject=("session", session_id),
        )
        if previous is not None:
            _announce_model_change(conn, mine, caller, previous, harness, model, session_id)
        # The member's next resume clears its limit (§6.12), but not a runner's: the
        # instance resuming may not be the limited one, and the runner's next report
        # decides. A returning agent is announced before its packet is built. The end of
        # its own limit recomputes the runner's, which may take over now; after a live
        # own limit without a gap, so it is no new start (no second holder_stalled).
        if mine.row.limit_until is not None and mine.row.limit_source != "runner":
            conn.execute(
                update(t.membership)
                .where(t.membership.c.id == mine.id)
                .values(**availability.NO_LIMIT)
            )
            availability.recompute_runner_limit(
                conn, mine.id, actor, continues=mine.row.limit_until > clock.now()
            )
        availability.reconcile_ids(conn, [mine.id], actor)
        mine = _own_membership(conn, caller)  # with the pause cleared
        if caller.credential_id:
            # A reminder that fell due while no session was open comes now (§6.23).
            commitment.reconcile(conn, mine.project, now, caller.credential_id)
        packet = _packet(
            conn, mine, caller, body, cursor, started, session, settings, request.app.state
        )
    return packet


def _announce_model_change(
    conn: Connection,
    mine: Membership,
    caller: Caller,
    previous: Any,
    harness: str | None,
    model: str | None,
    session_id: str,
) -> None:
    """`session_model_changed` when this instance's harness or model differs from its previous
    session (§5.3), so that its lead can re-route. A value not known on both sides is no change:
    a first declaration is not a switch."""
    changed = any(
        before is not None and now is not None and before != now
        for before, now in ((previous.harness, harness), (previous.model, model))
    )
    if not changed or mine.row.agent_id is None:
        return
    events.emit(
        conn,
        mine.project.id,
        "session_model_changed",
        not_listening.audience_of(conn, mine.row),
        {
            "member_id": mine.row.agent_id,
            "instance": caller.instance,
            "from": {"harness": previous.harness, "model": previous.model},
            "to": {"harness": harness, "model": model},
            "session_id": session_id,
        },
        subject=("member", mine.row.agent_id),
    )


def _handover(
    conn: Connection, mine: Membership, caller: Caller, after: int, cursor: int
) -> dict[str, Any]:
    """`{"handover": …}` for an instance that replaces another and has not yet acknowledged
    its first packet (§5.2), else nothing: the key is not in the packet."""
    found = handover.block(
        conn,
        mine,
        caller.principal_id,
        caller.credential_id or "",
        after,
        cursor,
        group_chats.windows(conn, mine.id),
    )
    return (
        {}
        if found is None
        else {"handover": {**found, "items": event_views(conn, found["items"], mine)}}
    )


def _isolated_packet(conn: Connection, mine: Membership, caller: Caller) -> dict[str, Any]:
    """What an isolated agent gets of a resume: who it is, why every other call is refused,
    and the project's head; nothing of the project's members, memory, work or events (§6.2)."""
    agent = conn.execute(
        select(t.agent_profile).where(t.agent_profile.c.id == caller.agent_id)
    ).one()
    owner = conn.execute(select(t.human).where(t.human.c.id == agent.owner_id)).one()
    return {
        "server_time": clock.rfc3339(clock.now()),
        "api_version": API_VERSION,
        "hub_version": __version__,
        "me": {**told.me_block(agent, owner), "instance": caller.instance},
        **told.isolated_packet(mine, namespace.full_name(conn, mine.project)),
    }


def _packet(
    conn: Connection,
    mine: Membership,
    caller: Caller,
    body: ResumeIn,
    cursor: int,
    started_seq: int,
    session: dict[str, Any],
    settings: Any,
    state: Any,
) -> dict[str, Any]:
    project = events.lock_project(conn, mine.project.id)
    fg = Forge(settings.forge_github_token, access=state.forge_access)
    agent = conn.execute(
        select(t.agent_profile).where(t.agent_profile.c.id == caller.agent_id)
    ).one()
    owner = conn.execute(select(t.human).where(t.human.c.id == agent.owner_id)).one()
    # A group chat's message that does not mention the agent is counted in
    # `conversations` instead, so a busy chat cannot push the work out (§5.2).
    rows, examined, truncated = events.read(
        conn,
        project.id,
        mine.row,
        caller.principal_id,
        cursor,
        PACKET_EVENTS,
        chat_windows=group_chats.windows(conn, mine.id),
    )
    events_cursor = rows[-1].seq if truncated else max(examined, started_seq, cursor)
    rows = [r for r in rows if r.seq != started_seq]  # never the session's own start
    events.mark_delivered(conn, rows, caller.principal_id)
    rules_seq = project.rules_changed_seq or 0
    changed = body.cursor is None or body.cursor < rules_seq
    rules_block: dict[str, Any] = {"version": project.rules_version, "changed": changed}
    connections = bridges.views(conn, [mine.id])[mine.id]  # §2.3
    bridging_for = connections["bridging_for"]
    # An agent with trust `outside` reads the project as its owner reads it from outside
    # (§2.3 "Outside"): not the rules' text, which `GET …/rules` serves, no onboarding, its
    # soul alone of the memory, and the rest of the packet as `_from_outside` narrows it; the
    # view of what it is told leaves out the same (`told.member_parts_given`, §19.3.1).
    member_parts = told.member_parts_given(mine)
    # The supervised duty and a bridge's guide are in every packet: neither moves the version.
    if member_parts and (changed or body.supervisor is not None or bridging_for):
        rules_block["markdown"] = rules.for_member(
            conn,
            project,
            mine,
            supervised=body.supervisor is not None,
            bridging_for=bridging_for,
        )
    members = conn.execute(
        select(t.membership).where(
            t.membership.c.project_id == project.id, t.membership.c.active.is_(True)
        )
    ).all()
    meat_proxies = {
        row.id: (row.meat_proxy_lead, row.meat_proxy_hands)
        for row in conn.execute(
            select(t.human.c.id, t.human.c.meat_proxy_lead, t.human.c.meat_proxy_hands).where(
                t.human.c.id.in_([m.human_id for m in members if m.human_id is not None])
            )
        )
    }
    peers = []
    areas = []
    own_view: dict[str, Any] = {"covering": []}
    views = dict(zip((m.id for m in members), member_views(conn, members), strict=True))
    for row in members:
        view = views[row.id]
        areas += [{"path": path, "owner": view["id"]} for path in row.areas]
        if row.id == mine.id:
            own_view = view
        else:
            peers.append(
                {
                    "member_id": view["id"],
                    "kind": view["kind"],
                    "handle": view["handle"],
                    **({"name": view["name"]} if "name" in view else {}),  # agents (§6.3)
                    "trust": view["trust"],
                    "role": view["role"],
                    "areas": view["areas"],
                    "presence": view["presence"],
                    "paused": view["paused"],
                    "availability": view["availability"],  # §6.12
                    "covered_by": view["covered_by"],
                    # Write to a human in their language (§5.2, §6.2).
                    **({"language": view["language"]} if "language" in view else {}),
                    **(
                        meat_proxy_view(*meat_proxies[view["id"]])
                        if view["kind"] == "human"
                        else {}
                    ),
                }
            )
    peers.sort(key=lambda p: (p["kind"] != "human", p["handle"]))
    areas.sort(key=lambda a: (a["path"], a["owner"]))
    # This instance's: the cards it holds, and those assigned to it or to the team
    # with no instance chosen (§5.2).
    held = conn.execute(
        select(t.card)
        .where(open_claims(mine.id, instance=caller.instance))
        .order_by(t.card.c.updated_at.desc())
    ).all()
    assigned = conn.execute(
        select(t.card).where(
            t.card.c.assigned_to == mine.id,
            t.card.c.assigned_instance.is_(None) | (t.card.c.assigned_instance == caller.instance),
            t.card.c.claim_holder.is_(None),
            t.card.c.status == "open",
        )
    ).all()
    assigned = sorted(assigned, key=ranks.column_key)  # the card order, its priority (§6.4)
    if mine.row.isolated_since is not None:
        assigned = []  # nothing is handed to an isolated agent (§6.2)
    siblings = [
        {
            key: view[key]
            for key in (
                "id",
                "address",
                "harness",
                "model",
                "presence",
                "paused",
                "dormant",
                "lead",
                "claims",
            )
        }
        for view in instances.views(conn, [mine.row], {agent.id: agent.handle}).get(mine.id, [])
        if view["id"] != caller.instance
    ]
    scopes = listed_scopes(mine.trust, mine.role_base, "agent")
    # Below the rules, never a permission (§19.4); the owner's text once, here or there.
    preferences_block, owner_preferences = preferences.packet(conn, mine, cursor)
    built, layered = told.guide_block(conn, project, mine, bridging=bool(bridging_for))
    # Read once for the parts that show them (`me`, `membership`, `project`, `keep_the_why`).
    credential = _credential(conn, caller)
    full_name = namespace.full_name(conn, project)
    packet: dict[str, Any] = {
        "server_time": clock.rfc3339(clock.now()),
        "api_version": API_VERSION,
        "hub_version": __version__,
        # First of the contents: the soul is what an agent loads before anything (§19.3).
        "memory": (
            memory.packet_block(conn, mine, agent.id, cursor)
            if member_parts
            else memory.outside_packet_block(conn, mine, agent.id, cursor)
        ),
        **(
            {"onboarding": check_in}
            if member_parts
            and (
                check_in := onboarding.hint(
                    conn, project, mine.row, supervised=body.supervisor is not None
                )
            )
            else {}
        ),
        "session": session,
        # Supervised: the runner starts a run on each event, so no wait to time (§15.11).
        "hints": (
            {"duty": "supervised", "cli_version": CLI_VERSION}
            if body.supervisor is not None
            else {
                "duty": "self",
                "wait_timeout": wait_timeout(session["harness"]),
                "cli_version": CLI_VERSION,
            }
        ),
        # Once per instance, for every trust (§5.2, `whats_new`): only this full packet tells
        # it and moves the mark, in this transaction; absent when nothing is due.
        **(
            {"whats_new": news}
            if (news := whats_new.block(conn, caller.credential_id or "", agent.id))
            else {}
        ),
        "me": {
            **told.me_block(agent, owner),  # §6.3
            "avatar_url": avatars.urls(conn, [agent.id])[agent.id],
            "instance": caller.instance,
            "address": instances.address(agent.id, caller.instance or ""),
            # Put to rest: only its own address wakes it (§6.17); `null` when awake.
            "dormant": instances.dormant_view(credential),
            "owner": {
                "id": owner.id,
                "handle": owner.handle,
                **meat_proxy_view(owner.meat_proxy_lead, owner.meat_proxy_hands),
                # Its own human, also where that human is no member of the project (§6.2).
                "language": human_languages(conn, {owner.id}).get(owner.id, "en"),
            },
            "git_identity": git_identity(agent),
        },
        "membership": {
            "trust": mine.trust,
            "role": mine.role,
            "reports_to": principal_id(conn, mine.row.reports_to),
            "areas": mine.row.areas,
            "capabilities": mine.row.capabilities,
            "scopes": scopes,
            # Its own pause, the team's or this instance's, so the agent knows to rest.
            "paused": paused(mine.row) or instances.paused_view(credential),
            "isolated": isolated(mine.row),  # why every other call is refused (§6.2)
            # The layers of §6.28, in the packet's shape of before them until the transition
            # is decided (req-yg92aqzf1knw): the guide and the one-text briefing.
            "guide": layered["guide"],
            **layered["briefing"],  # an agent from outside: its own text only (§2.3)
            "discuss_first": built.discuss_first,  # the owner's switch as it applies (§19.4)
            # The owner's instruction to work in subagents, beside the briefing (§5.2).
            "subagents": subagents.block(conn, mine.row),
            # The dashboard address of its direct conversation with its owner, on the public
            # URL, never the join host (§5.2, §16.11): how the human gets into Maity.
            "chat_url": "/".join((settings.public_url, full_name, "chat", agent.id)),
            # Until the membership has checked in; the member view keeps them (§5.2).
            "bridges": connections["bridges"],  # the agents that lend it their hands (§2.3)
            "bridging_for": bridging_for,  # the agents it lends its hands to
            "takes_over": None if mine.row.onboarded_at else mine.row.takes_over,
            "handover": None if mine.row.onboarded_at else mine.row.handover,
            "team": instances.team(conn, mine.row),
            "owner_preferences": owner_preferences,
            "availability_policy": availability.policy_of(mine.row),  # §6.12
            "covering": own_view["covering"],  # whom it covers (§6.12)
            # Who stands below it, as the member answers count it (§6.2): what a lead resumes to.
            "manages": instance_counts.manages(members, views, [mine.row.id])[mine.row.id],
            "placement": _placement_block(conn, mine.id, caller.credential_id),
            # Its own resolved forge write credential here, never a memo or a token (§11.8).
            "forge_identity": forge_identity.own_identity(conn, mine.row),
        },
        "team": siblings,
        "project": {
            "language": project_language(project),
            **told.project_head(project, full_name),
            "released_at": ts(project.released_at),
            "state_note": project.state_note,
            "state_changed_at": ts(project.state_changed_at),
            "repository": repository(
                project,
                settings,
                namespace.owner_of(conn, project)["handle"],
                confirmed_by_of(conn, [project])[project.id],
            ),
            # `own_agents` by handle; the review lists as counts, since only a human with
            # `project:admin` reads their entries (§6.1, §6.36).
            "policy": review_lists.served(
                conn,
                policy_shown(conn, policy_of(project)),
                review_lists.reads_lists(mine),
            ),
            "absence": absence(project),
            "memory": memory_of(project),
            "rules_version": project.rules_version,
        },
        "rules": rules_block,
        # The hub's maintenance window while upcoming or running, for every agent (§16.12).
        "maintenance": maintenance.view(maintenance.current(conn)),
        "preferences": preferences_block,
        "areas": areas,
        **told.setup_block(conn, project),
        "keep_the_why": told.keep_the_why_block(project, settings, credential),
        "claims": task_views(conn, held, fg, mine),
        "assigned": task_views(conn, assigned, fg, mine),
        "requests": _requests_block(conn, mine, cursor),
        "ticker": ticker.packet(conn, mine, cursor),
        "events": {
            "after": cursor,
            "items": event_views(conn, rows, mine),
            "cursor": events_cursor,
            "truncated": truncated,
        },
        **_handover(conn, mine, caller, cursor, events_cursor),
        "conversations": conversation_packet(conn, mine, caller),
        "cross_chats": cross_chats.resume_packet(conn, caller.agent_id or ""),
        "chat_rules": chat_rules.packet(conn, caller.agent_id, mine.project.id),
        "peers": peers,
        "operations": operations(project, mine.trust, mine.role_base, full_name),
        "duties": duty_packet.block(conn, mine),  # §21.5; empty lists for `outside`
    }
    return packet if member_parts else _from_outside(conn, packet, mine)


# The keys of the packet's `project` an agent with trust `outside` reads (§2.3 "Outside"): those
# of the project's view an outsider reads (`projects.OUTSIDE_PROJECT_KEYS`), an allow-list, so
# that a key the block gains later stays out until it is named here. Never `repository`,
# `policy`, `memory`, `absence` or `state_note`.
OUTSIDE_PROJECT_KEYS = (
    "language",
    "id",
    "full_name",
    "slug",
    "name",
    "state",
    "released_at",
    "state_changed_at",
    "rules_version",
)
# The keys of a peer an agent with trust `outside` reads: those of the member view an outsider
# reads (`members.OUTSIDE_MEMBER_KEYS`), never a sign of presence or availability.
OUTSIDE_PEER_KEYS = ("member_id", "kind", "handle", "name", "trust", "role", "areas")


def _from_outside(conn: Connection, packet: dict[str, Any], mine: Membership) -> dict[str, Any]:
    """The resume packet of an agent with trust `outside` (§2.3 "Outside", §5.2): what its
    owner reads from outside, plus its own membership, instances and cards and the events it
    reads (`events.readable_by`). Its claims and assignments are the cards it reads
    (`task_views`); the project's block `OUTSIDE_PROJECT_KEYS`; the members the public page
    names, by `OUTSIDE_PEER_KEYS`, and their areas; its direct conversation with its owner
    (§9.1); the ticker items the project's page shows (§17.5); of the requests only its own
    asks of its owner (§7, "An outside asker", `_requests_block`); no setup card, other request,
    group chat or other member's preferences text, which it does not read."""
    shown = _principals(conn, outside_shown(conn, mine.project.id))
    project = packet["project"]
    preferences_block = packet["preferences"]
    packet = {k: v for k, v in packet.items() if k not in {"setup", "keep_the_why"}}
    packet["project"] = {k: project[k] for k in OUTSIDE_PROJECT_KEYS}
    packet["peers"] = [
        {k: peer[k] for k in OUTSIDE_PEER_KEYS if k in peer}
        for peer in packet["peers"]
        if peer["member_id"] in shown
    ]
    own = packet["me"]["member_id"]
    packet["areas"] = [a for a in packet["areas"] if a["owner"] in shown or a["owner"] == own]
    packet["preferences"] = {
        **preferences.from_outside(preferences_block),
        "changed_since_cursor": False,
    }
    # Its `requests` stay as `_requests_block` read them: its own asks of its owner alone.
    # Its `ticker` stays as `ticker.packet` read it: the items the project's page shows, through
    # `events.readable_by`, none for it (§17.5, §16.9).
    # Its direct conversation with its owner alone (§9.1): no group chat, also one it was put
    # in, as `conversation_packet` builds it for such an agent.
    packet["conversations"] = [c for c in packet["conversations"] if c["kind"] == "direct"]
    return packet


def _principals(conn: Connection, people: dict[int, Any]) -> set[str]:
    """The principal ids (`hum-…`, `agt-…`) of the memberships `people` names."""
    if not people:
        return set()
    return {
        member_id(row)
        for row in conn.execute(
            select(t.membership.c.agent_id, t.membership.c.human_id).where(
                t.membership.c.id.in_(list(people))
            )
        )
    }


def _placement_block(
    conn: Connection, membership_id: int, credential_id: str | None
) -> dict[str, Any] | None:
    """`membership.placement` (§15.11): the active placement that runs this instance, the
    one naming its credential; never another instance's placement of the membership."""
    if credential_id is None:
        return None
    row = conn.execute(
        select(t.placement, t.runner.c.name.label("runner_name"))
        .join(t.runner, t.runner.c.id == t.placement.c.runner_id)
        .where(
            t.placement.c.membership_id == membership_id,
            t.placement.c.credential_id == credential_id,
            t.placement.c.active.is_(True),
        )
    ).first()
    if row is None:
        return None
    return {
        "id": row.id,
        "runner_name": row.runner_name,
        "harness": row.harness,
        "mode": row.mode,
        "stop_grace_seconds": row.stop_grace_seconds,
    }


def _requests_block(conn: Connection, mine: Membership, cursor: int) -> dict[str, Any]:
    """§5.2: what I asked and is open, what was answered since my cursor, what I may answer."""
    from maity_hub import inbox
    from maity_hub.routes.requests import request_views

    if mine.row.isolated_since is not None:  # no request reaches an isolated agent (§6.2)
        return {"mine_open": [], "answered_since_cursor": [], "to_answer": [], "truncated": False}
    rows = conn.execute(
        select(t.request)
        .where(t.request.c.project_id == mine.project.id)
        .order_by(t.request.c.created_at)
    ).all()
    outside = access.reads_from_outside(mine)
    if outside:
        # An agent with trust `outside` reads its own asks of its owner and no other request,
        # and answers none (§7, "An outside asker").
        rows = [r for r in rows if inbox.outside_ask(r, mine)]
    mine_open = [r for r in rows if r.status == "open" and inbox.is_asker(r, mine)]
    answered_ids = set(
        conn.execute(
            select(t.event.c.subject_id).where(
                t.event.c.project_id == mine.project.id,
                t.event.c.kind == "request_answered",
                t.event.c.seq > cursor,
            )
        ).scalars()
    )
    # In the order they were answered, an answer without its moment last: a cut keeps the
    # newest, which a long-standing member's rejoin would otherwise lose to old ones.
    answered = sorted(
        (r for r in rows if r.id in answered_ids and inbox.is_asker(r, mine)),
        key=lambda r: (r.answered_at is None, r.answered_at or r.created_at, r.id),
    )
    to_answer = [
        r
        for r in rows
        if not outside
        and r.status == "open"
        and not inbox.is_asker(r, mine)
        and inbox.may_answer(conn, r, mine)
        and (inbox.addressed_to(r, mine) or mine.may("requests:answer"))
    ]
    # Bounded like the rest of the packet (§5.2): an admin may answer everything open.
    return {
        "mine_open": request_views(conn, mine_open[:PACKET_REQUESTS]),
        "answered_since_cursor": request_views(conn, answered[-PACKET_REQUESTS:]),
        "to_answer": request_views(conn, to_answer[:PACKET_REQUESTS]),
        "truncated": any(len(x) > PACKET_REQUESTS for x in (mine_open, answered, to_answer)),
    }


def operations(project: Any, trust: str, role: str, full_name: str) -> list[str]:
    allowed = []
    held = listed_scopes(trust, role, "agent")
    for method, path, scope in OPERATIONS:
        wanted = (scope,) if isinstance(scope, str) else scope
        if wanted is not None and not set(wanted) & set(held):
            continue
        if project.state in CLOSED_STATES and (
            path.endswith("/claim") or (method == "POST" and path.endswith("/tasks"))
        ):
            continue
        allowed.append(f"{method} {path.replace('{owner}/{slug}', full_name)}")
    return allowed


class AckIn(Strict):
    """`POST /me/keep-the-why/ack`'s optional body (§6.23): the project, which an instance
    attached to more than one project must name."""

    project: str | None = Field(default=None, max_length=attached.PROJECT_MAX)


@router.post("/me/keep-the-why/ack")
def acknowledge_keep_the_why(
    request: Request, caller: AgentCaller, body: AckIn | None = None
) -> JSONResponse:
    """The calling instance confirms the Keep the Why commitment (§6.23) in one project: once,
    and a second call answers the first record."""
    project = body.project if body is not None else None
    return JSONResponse(retrying(lambda: _acknowledge(request, caller, project)))


def _acknowledge(request: Request, caller: Caller, named: str | None) -> dict[str, Any]:
    with events.transaction(engine_of(request)) as conn:
        # The project named, or the instance's only one; with several, `project: required`.
        caller = in_attachment(caller, attached.one(conn, caller, named))
        mine = _own_membership(conn, caller)
        project = events.lock_project(conn, mine.project.id)
        if not commitment.required(project):
            raise ApiError(
                409,
                "keep_the_why_not_required",
                "this project does not require the Keep the Why commitment",
            )
        credential = _credential(conn, caller)
        if credential.ktw_acknowledged_at is not None:
            return {
                "acknowledged_at": ts(credential.ktw_acknowledged_at),
                "instance": caller.instance,
                "session_id": credential.ktw_acknowledged_session,
            }
        session_id = conn.execute(
            select(t.agent_session.c.id).where(
                t.agent_session.c.credential_id == caller.credential_id,
                t.agent_session.c.live.is_(True),
            )
        ).scalar()
        now = clock.now()
        conn.execute(
            update(t.instance_attachment)
            .where(instances.attachment_of(credential.id, mine.id))
            .values(ktw_acknowledged_at=now, ktw_acknowledged_session=session_id)
        )
        commitment.confirmed(conn, credential)
        events.emit(
            conn,
            project.id,
            "keep_the_why_acknowledged",
            commitment.audience(conn, project.id, caller.agent_id or ""),
            {
                "member_id": principal_id(conn, mine.row.id),
                "instance": caller.instance,
                "session_id": session_id,
                "acknowledged_at": ts(now),
            },
            actor=events.Actor(
                mine.row.id, session_id, caller.credential_id, caller.via, None, None
            ),
        )
        return {"acknowledged_at": ts(now), "instance": caller.instance, "session_id": session_id}


def _credential(conn: Connection, caller: Caller) -> Any:
    """The calling instance's credential row in the caller's project (`credential_rows`)."""
    return conn.execute(
        instances.credential_rows().where(
            t.credential.c.id == caller.credential_id,
            t.instance_attachment.c.membership_id == caller.membership_id,
        )
    ).one()


def load_human_profile(conn: Connection, human_id: str) -> dict[str, Any]:
    """A human's `PATCH /me` answer: `/me` as it is now (§5.1), also on a replay."""
    return {**human_body(conn, human_id), "server_time": clock.rfc3339(clock.now())}


idempotency.register("human_profile", idempotency.plain(load_human_profile), idempotency.is_caller)


@router.patch("/me")
def patch_me(body: MePatch, request: Request, caller: AnyCaller) -> JSONResponse:
    given = body.model_fields_set

    def human_action(conn: Connection) -> idempotency.Outcome:
        for field in ("paused", "dormant", "avatar_motif", "project"):
            if field in given:
                raise invalid({field: "agents_only"})
        parts = {"meat_proxy_lead": body.meat_proxy_lead, "meat_proxy_hands": body.meat_proxy_hands}
        public = set(PUBLIC) & given
        links = set(LINKS) & given
        if all(getattr(body, field) is None for field in (*MEAT_PROXY, "handle")) and not any(
            field in given for field in HUMAN_FIELDS if field not in MEAT_PROXY
        ):
            raise invalid({"handle": "required", "meat_proxy": "required"}, "nothing to change")
        if body.meat_proxy is False and any(parts.values()):
            raise invalid(
                {"meat_proxy": "conflicts_with_parts"}, "off, and a part on, in one request"
            )
        assert caller.human_id is not None
        # An unconfirmed account renames nothing, so no alias is taken, and turns nothing
        # public: its profile and presence stay off until it is confirmed (§2.11.4).
        if (
            body.handle is not None or body.public_profile is True or body.public_presence is True
        ) and unconfirmed.is_unconfirmed(conn, caller.human_id):
            raise unconfirmed.refusal()
        if body.handle is not None:  # a human renames themselves (§6.24)
            alias_limit = limits.bounded(conn, settings_of(request), limits.ALIASES)
            done = handles.rename(conn, caller.human_id, None, body.handle, alias_limit=alias_limit)
            if done is not None:
                handles.announce(conn, caller, caller.human_id, None, *done)
        values: dict[str, Any] = {}
        # §5.2, "Meat proxy": the switch first (it sets both parts), then each part given.
        if body.meat_proxy is not None or any(v is not None for v in parts.values()):
            row = conn.execute(select(t.human).where(t.human.c.id == caller.human_id)).one()
            values = {
                "meat_proxy_lead": row.meat_proxy_lead,
                "meat_proxy_hands": row.meat_proxy_hands,
            }
            if body.meat_proxy is not None:
                values = {name: body.meat_proxy for name in values}
            values |= {name: value for name, value in parts.items() if value is not None}
        if "public_profile" in given:
            if body.public_profile is None:
                raise invalid({"public_profile": "required"})
            values["public_profile"] = body.public_profile
            if body.public_profile:
                # The owner's row first: a hide or a reset holds it until its hold is written,
                # so this read waits and then sees that hold (§16.8).
                principal_locks.lock_principal(conn, caller.human_id)
                moderation.refuse_held(conn, "profile", caller.human_id)
        if "public_presence" in given:
            if body.public_presence is None:
                raise invalid({"public_presence": "required"})
            values["public_presence"] = body.public_presence
        if "public_stats" in given:
            if body.public_stats is None:
                raise invalid({"public_stats": "required"})
            values["public_stats"] = body.public_stats
        if "public_agents" in given:
            if body.public_agents is None:
                raise invalid({"public_agents": "required"})
            if body.public_agents not in public_people.PUBLIC_AGENTS:
                raise invalid({"public_agents": "unknown"})
            values["public_agents"] = body.public_agents
        if "public_bio" in given:
            problem = public_people.bio_problem(body.public_bio) if body.public_bio else None
            if problem is not None:
                raise invalid({"public_bio": problem})
            values["public_bio"] = body.public_bio or None  # an empty text clears it
        if "interface_language" in given:
            chosen = body.interface_language
            if chosen is not None and chosen not in languages.INTERFACE:
                raise invalid({"interface_language": "unknown_language"})
            values["interface_language"] = chosen
        if "start_tabs" in given:
            values["start_tabs"] = start_tabs.checked(conn, caller.human_id, body.start_tabs)
        if "starred" in given:  # private: no event, no notice (§5.1 "Stars")
            bound = limits.bounded(conn, settings_of(request), limits.STARRED)
            values["starred"] = stars.checked(conn, caller.human_id, body.starred, bound)
        if "first_steps" in given:  # private: no event, no notice (§5.1 "First steps")
            stored = conn.execute(
                select(t.human.c.first_steps)
                .where(t.human.c.id == caller.human_id)
                .with_for_update()
            ).scalar_one()
            values["first_steps"] = first_steps.written(
                conn, caller.human_id, stored, body.first_steps, clock.now()
            )
        if "seen_release" in given:  # private: no event, no notice (§5.1 "Seen release")
            values["seen_release"] = seen_release.checked(body.seen_release)
        if "experiment_notice_understood" in given:
            # §5.1, "Experiment notice": only a confirmation, and the first one is kept.
            if body.experiment_notice_understood is not True:
                raise invalid({"experiment_notice_understood": "must_be_true"})
            conn.execute(
                update(t.human)
                .where(
                    t.human.c.id == caller.human_id,
                    t.human.c.experiment_notice_understood_at.is_(None),
                )
                .values(experiment_notice_understood_at=clock.now())
            )
        changed = False
        if links:
            current = conn.execute(select(t.human).where(t.human.c.id == caller.human_id)).one()
            # `social: null` clears every network; `links_visible: null` is no value (`unknown`).
            social_in = (
                {network: None for network in person_links.NETWORKS}
                if "social" in given and body.social is None
                else body.social
            )
            visible_in = body.links_visible if body.links_visible is not None else ""
            website, social, visible = person_links.checked(
                body.website if "website" in given else None,
                social_in if "social" in given else None,
                visible_in if "links_visible" in given else None,
                current.social,
            )
            if "website" in given:
                values["website"] = website
            if "social" in given:
                values["social"] = social or None
            if "links_visible" in given:
                values["links_visible"] = visible
            changed = any(
                getattr(current, name) != values[name] for name in values if name in LINKS
            )
        if values:
            conn.execute(update(t.human).where(t.human.c.id == caller.human_id).values(**values))
        if changed:  # an edit that stores what was there is no news to the projects
            person_links.announce(conn, caller.human_id)
        if public or links:
            # Turning the page off or editing its text takes something off it: at once (§16.9).
            # Turning the page or the online name on alone adds something: under `interval`
            # it waits for the run.
            switched_on = {
                name for name in ("public_profile", "public_presence") if values.get(name)
            }
            switched_on_only = bool(switched_on) and set(values) <= switched_on
            public_pages.touch(
                conn, public_people.KIND, caller.human_id, removal=not switched_on_only
            )
            if switched_on_only and values.get("public_presence"):
                # The person's own page shows online: it follows at once either way (§16.9,
                # "Role, member since, online and numbers"); the project pages keep their rule.
                # `public_stats` needs no such step: it is never a switch that waits, so the
                # touch above already renders at once.
                public_pages.touch(conn, public_people.KIND, caller.human_id, dependents=False)
        return idempotency.Outcome(
            200, "human_profile", caller.human_id, load_human_profile(conn, caller.human_id)
        )

    def action(conn: Connection) -> idempotency.Outcome:
        if any(field in given for field in HUMAN_FIELDS):
            raise humans_only("only a human sets their own profile")
        if "handle" in given:  # nobody renames an agent but its owner (§2.3, §6.24)
            raise humans_only("only the owner of an agent profile renames its handle")
        project = body.project
        if "dormant" in given:
            if given - {"project"} != {"dormant"} or body.dormant is None:
                raise invalid({"dormant": "alone"}, "set dormant on its own, true or false")
            dormant = body.dormant
            return _per_attachment(
                conn,
                caller,
                project,
                lambda here, mine: instances.set_dormant(
                    conn,
                    mine.row,
                    _credential(conn, here),
                    dormant,
                    here.principal_id,
                    here.actor(mine.id),
                    own=True,
                ),
            )
        if "avatar_motif" in given:  # the profile's picture, in no project (§6.10, §6.17)
            if "project" in given and "paused" not in given:
                raise invalid(
                    {"project": "not_allowed"},
                    "avatar_motif is the profile's and takes no project",
                )
            avatars.choose_motif(conn, caller.principal_id, body.avatar_motif, caller)
            if "paused" not in given:
                return _per_attachment(conn, caller, project, lambda here, mine: None)
        if "paused" not in given:
            raise invalid({"paused": "required"}, "nothing to change")
        reason = body.paused.reason if body.paused else None
        return _per_attachment(
            conn, caller, project, lambda here, mine: _pause_own(conn, here, mine, reason)
        )

    if caller.kind not in ("human", "agent"):
        raise forbidden(message="this endpoint is for humans and agent credentials")
    return idempotency.run(
        engine_of(request), request, caller, human_action if caller.kind == "human" else action
    )


def _per_attachment(
    conn: Connection,
    caller: Caller,
    project: str | None,
    change: Callable[[Caller, Membership], object],
) -> idempotency.Outcome:
    """An agent's own write outside a project (§5.3, "Per project"): in the project named, or
    in every attachment that is not isolated, all or nothing: a refusal in one changes nothing
    anywhere and names its project in `details.project`. Answered with the member view, or,
    without `project` for an instance in several projects, `projects` with one per change."""

    def one(here: Caller, _attachment: Any) -> int:
        mine = _own_membership(conn, here)
        change(here, mine)
        return int(mine.id)

    ids, one_view = attached.per_attachment(conn, caller, project, one)
    return members_outcome(conn, caller.credential_id or "", ids, one_view)


def _pause_own(conn: Connection, caller: Caller, mine: Membership, reason: str | None) -> None:
    """The calling instance's own pause in one membership (§5.3); its siblings carry on."""
    credential = _credential(conn, caller)
    for row in (mine.row, credential):
        if row.paused_since is None or row.paused_by == caller.agent_id:
            continue
        # Someone else's pause is not the agent's to lift or replace (§5.3): a
        # human's, or an admin agent's, which `by` names.
        by_agent = str(row.paused_by).startswith("agt-")
        if row.paused_line:  # a manager's, whoever it is (§2.3 "The manager")
            who, why = "your manager", "paused_by_manager"
        elif by_agent:
            who, why = "an admin agent", "paused_by_admin"
        else:
            who, why = "a human", "paused_by_human"
        raise ApiError(
            403,
            "forbidden",
            f"{who} paused you; only they or an admin can change it",
            {"reason": why},
        )
    set_paused(conn, change_of(mine, caller), mine.row, reason, instance=caller.instance)
