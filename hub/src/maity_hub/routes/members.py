"""Members of a project and their credentials (docs/api.md §6.2, §5.3, §10)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import Field, StringConstraints, field_validator
from pydantic_core import PydanticCustomError
from sqlalchemy import Connection, select, update

from maity_hub import (
    access,
    admin_agents,
    agent_owners,
    attached,
    attachments,
    availability,
    bridges,
    briefings,
    cards,
    clock,
    cross_owner,
    foreign_agent,
    group_chats,
    idempotency,
    instance_counts,
    instances,
    isolation,
    jcs,
    join_revocation,
    line,
    namespace,
    person_links,
    pins,
    placements,
    project_roles,
    restricted,
    rules,
    seats,
    subagents,
    takeovers,
)
from maity_hub import tables as t
from maity_hub.access import Membership, member_row, member_row_or_removed, membership
from maity_hub.auth.caller import Caller
from maity_hub.auth.revocation import revoke
from maity_hub.deps import AnyCaller, engine_of
from maity_hub.errors import ApiError, forbidden, humans_only, invalid, not_found
from maity_hub.events import Actor, emit, lock_project
from maity_hub.models import Strict, markdown
from maity_hub.namespace import ProjectRoute
from maity_hub.notifications import security_events
from maity_hub.scopes import (
    EXPERT_FIELD_ROLES,
    MEMBER_RULE_ROLES,
    OUTSIDE,
    ROLES,
    TRUSTS,
    in_admin_team,
)
from maity_hub.views import (
    credential_view,
    human_paused,
    member_view,
    member_views,
    principal_id,
)

router = APIRouter(route_class=ProjectRoute)

CAPABILITIES = ("tag",)
# A repository path; nothing that could leave a code span in the join page.
AREA = re.compile(r"[A-Za-z0-9._/-]{1,255}")
REVOKED_LISTED = timedelta(days=30)
EXPERT_FOR_MAX = 120  # characters (§6.2)
EXPERT_SOURCES_MAX = 20
EXPERT_FIELDS = frozenset({"expert_for", "expert_sources"})


class PausedIn(Strict):
    reason: str = markdown(min_length=1)


class AvailabilityPolicyIn(Strict):
    """Fields not named keep their current value (§6.12)."""

    on_unavailable: str | None = None
    substitutes: list[str] | None = Field(default=None, max_length=availability.MAX_SUBSTITUTES)
    grace_minutes: int | None = None


class MemberPausedIn(PausedIn):
    instance: str | None = Field(default=None, max_length=5)  # one agent instance (§5.3)


class MemberPatch(Strict):
    team: instances.TeamIn | None = None
    owner_preferences: bool | None = None
    # The owner's override of their "discuss first" preference (§19.4); null follows it.
    discuss_first: bool | None = None
    # The owner's instruction to work in subagents and its language (§3.1, §6.2).
    subagents: bool | None = None
    subagents_language: str | None = Field(default=None, max_length=16)
    # An expert's fields (§2.3 "The expert", §6.2): what it answers about and the path
    # prefixes it learned; `null` clears one.
    expert_for: str | None = Field(default=None, max_length=EXPERT_FOR_MAX)
    expert_sources: list[str] | None = Field(default=None, max_length=EXPERT_SOURCES_MAX)
    availability_policy: AvailabilityPolicyIn | None = None
    trust: str | None = None
    role: str | None = None
    reports_to: str | None = None
    areas: list[str] | None = Field(default=None, max_length=50)
    capabilities: list[str] | None = Field(default=None, max_length=20)
    paused: MemberPausedIn | None = None
    # One instance's rest or wake: `{"dormant": true|false, "instance": "<id>"}` (§6.17).
    dormant: bool | None = None
    # Lifting one instance's pause: `{"paused": null, "instance": "<id>"}` (§5.3).
    instance: str | None = Field(default=None, max_length=5)
    briefing: str | None = markdown(default=None)
    # A human's language is their notification settings' (§6.2, §18.4), changed only
    # there by the human: here it is `read_only`.
    language: Any = None

    @field_validator("language", mode="before")
    @classmethod
    def _language_read_only(cls, _value: Any) -> Any:
        raise PydanticCustomError("read_only", "a human sets their language in their settings")

    @field_validator(
        "trust",
        "role",
        "reports_to",
        "areas",
        "capabilities",
        "paused",
        "dormant",
        "availability_policy",
        "briefing",
        "instance",
        "expert_for",
        "expert_sources",
        mode="before",
    )
    @classmethod
    def _no_lone_surrogate(cls, value: Any) -> Any:
        # Before the string type rejects it as `string_unicode`: the consent's code (§6.2).
        if jcs.has_lone_surrogate(value):
            raise PydanticCustomError("lone_surrogate", "a string holds a lone surrogate")
        return value


class RevokeIn(Strict):
    reason: str | None = markdown(default=None)


def _request(conn: Connection, request_id: str) -> dict[str, Any]:
    from maity_hub.routes.requests import load_request  # it imports this module's peers

    return load_request(conn, request_id)


def _member_patch_answer(conn: Connection, request_id: str) -> dict[str, Any]:
    """The `202` of this PATCH when it files the owner's consent, pair ids included."""
    from maity_hub.routes.requests import load_member_patch  # it imports this module's peers

    return load_member_patch(conn, request_id)


def _awaits_owner_consent(conn: Connection, caller: Caller, slug: str, member_id: str) -> bool:
    """The change waits for another owner's consent, so its tokens are checked before a model
    reads them. A caller who may apply the change at once, a manager inside its reach
    included, is not that case. A lookup that does not find the member is not either: the
    route's own answer stands."""
    try:
        mine = membership(conn, caller, slug)
        target = member_row(conn, mine.project.id, member_id)
    except ApiError:
        return False
    if not foreign_agent.is_foreign(conn, mine.row, target):
        return False
    agent_admin = mine.kind == "agent" and in_admin_team(mine.trust, mine.role)
    line_lead = not agent_admin and not mine.may("members:admin") and mine.may("line:lead")
    return not line_lead


def _refuse_outside_target(conn: Connection, caller: Caller, slug: str, member_id: str) -> None:
    """An agent with trust `outside` names only its own member in `PATCH …/members/{id}`
    (§2.3 "What it writes"): any other id, a member it reads or not and one that does not
    exist alike, answers `not_found` before the body or the member is judged, so the route
    tells it nothing of a member it does not read."""
    if caller.kind != "agent":
        return
    try:
        mine = membership(conn, caller, slug)
    except ApiError:
        return  # the route's own answer stands
    if access.reads_from_outside(mine) and member_id != mine.principal_id:
        raise not_found()


def _reject_foreign_tokens(slug: str, member_id: str, request: Request, caller: AnyCaller) -> None:
    """Before `MemberPatch` reads the body (§6.2). A fraction pydantic would reject, and a
    `1.0` it would accept as `true`, are both `not_an_integer` here."""
    with engine_of(request).begin() as conn:
        _refuse_outside_target(conn, caller, slug, member_id)
    raw: bytes = request.scope["state"].get("body", b"")
    if not raw:
        return
    with engine_of(request).begin() as conn:
        foreign = _awaits_owner_consent(conn, caller, slug, member_id)
    if foreign:
        foreign_agent.reject_tokens(raw)


def load_member(conn: Connection, membership_id: str) -> dict[str, Any]:
    """The answer of a member write. Only an admin or the member itself writes one,
    and both may read the briefing (§6.2)."""
    row = conn.execute(select(t.membership).where(t.membership.c.id == int(membership_id))).one()
    return member_view(conn, row, briefing=True)


def member_as_read(
    conn: Connection,
    mine: Membership | access.OutsideOwner | access.OutsideReader,
    row: Any,
) -> dict[str, Any]:
    """The member view `GET …/members/{id}` gives `mine` (§6.2): the briefing to the member
    itself and to `members:admin`; `owner`, `credentials`, `shared_environment` and
    `owner_preferences` to `members:admin` and to the agent's owner; a human's links where
    their `links_visible` admits the reader; `manages` to everyone. A `PATCH` answers with
    it too, for the same caller, so a client need not read the member again."""
    own = row.id == mine.id
    admin = mine.may("members:admin")
    details = admin or row.agent_id in _owned_agents(conn, mine)
    view = member_view(
        conn,
        row,
        briefing=own or admin,
        details=details,
        links=person_links.Reader(mine.row.human_id if mine.kind == "human" else None),
    )
    view["manages"] = instance_counts.for_member(conn, row)
    return view


def _answer_as_read(
    conn: Connection, caller: Caller, slug: str, membership_id: int
) -> dict[str, Any]:
    """`member_as_read` after a write: the caller's membership and the member's row read
    again, as the `GET` that follows would read them (the write may have changed either)."""
    row = conn.execute(select(t.membership).where(t.membership.c.id == membership_id)).one()
    return member_as_read(conn, membership(conn, caller, slug), row)


def _patched(
    conn: Connection, caller: Caller, slug: str, membership_id: int
) -> idempotency.Outcome:
    """The `200` of a member `PATCH` (§6.2): the member view as `GET` gives it to the caller."""
    view = _answer_as_read(conn, caller, slug, membership_id)
    return idempotency.Outcome(200, "member_read", str(membership_id), view)


def load_member_as_read(conn: Connection, membership_id: str, request: Request) -> dict[str, Any]:
    """A replayed member `PATCH`: the view `GET` gives the caller now, read with the caller's
    rights at the replay (§1.5, §6.2), never a briefing or detail their `GET` would withhold."""
    row = conn.execute(select(t.membership).where(t.membership.c.id == int(membership_id))).one()
    slug = namespace.name_of(conn, row.project_id)
    return _answer_as_read(conn, request.state.caller, slug, row.id)


def load_member_write(conn: Connection, membership_id: str, request: Request) -> dict[str, Any]:
    """A replayed member write stored as `member`. A member `PATCH` stored its keys so before
    it answered `member_read`, and those keys live for a day (§1.5): they replay as
    `member_read` does. The other writes that store `member` (`DELETE …/members/{id}`, the
    isolation, `PATCH /me`, `POST /me/limit`) keep their answer, `load_member`."""
    if getattr(request.scope.get("route"), "endpoint", None) is patch_member:
        return load_member_as_read(conn, membership_id, request)
    return load_member(conn, membership_id)


_IN_MEMBERS_PROJECT = idempotency.in_project(idempotency.column_of(t.membership, key=int))
idempotency.register("member_read", load_member_as_read, _IN_MEMBERS_PROJECT)
# Keys a member `PATCH` stored before it answered `member_read` replay as one (§1.5): those
# of its rulebook, owner and dormant paths as `member_team`, the rest as `member` (below).
idempotency.register("member_team", load_member_as_read, _IN_MEMBERS_PROJECT)


def credential_key(credential_id: str, membership_id: int) -> str:
    """A revocation's stored resource (§1.5): the credential in the membership of the route's
    project, `<credential id>@<membership id>`, so that its replay reads that attachment."""
    return f"{credential_id}@{membership_id}"


def _attachment_named(conn: Connection, key: str) -> Any | None:
    """The membership a stored revocation names, with the credential's id. A key from before
    an instance could sit in several projects names the credential alone: its one attachment
    that is not detached then, and none when it has several now, never one chosen."""
    credential_id, _, membership_id = key.partition("@")
    a = t.instance_attachment
    query = (
        select(t.membership, a.c.credential_id)
        .join(a, a.c.membership_id == t.membership.c.id)
        .where(a.c.credential_id == credential_id)
    )
    if membership_id:
        if not membership_id.isdigit():
            return None
        return conn.execute(query.where(a.c.membership_id == int(membership_id))).first()
    rows = conn.execute(query.where(a.c.detached_at.is_(None))).all()
    return rows[0] if len(rows) == 1 else None


def load_credential(conn: Connection, key: str) -> dict[str, Any]:
    """A credential's view in the membership `key` names (`credential_key`)."""
    target = _attachment_named(conn, key)
    if target is None:
        raise not_found()
    row = conn.execute(
        instances.credential_rows().where(
            t.credential.c.id == target.credential_id,
            t.instance_attachment.c.membership_id == target.id,
        )
    ).one()
    return credential_view(conn, row)


def _credential_project(conn: Connection, key: str) -> str | None:
    target = _attachment_named(conn, key)
    return None if target is None else str(target.project_id)


def _sees_credential(conn: Connection, mine: Membership, key: str) -> bool:
    """The read of the credentials list (§10), for a replayed revocation."""
    target = _attachment_named(conn, key)
    return target is not None and _manages_credentials(conn, mine, target)


_CREDENTIAL_IN_PROJECT = idempotency.in_project(_credential_project, _sees_credential)


def _sees_member(conn: Connection, membership_id: str, caller: Caller) -> bool:
    """A member write: one's own membership, also the one one's leave ended (its repeat
    replays, §6.2), or a member of a project the caller reads now."""
    row = conn.execute(
        select(t.membership.c.human_id, t.membership.c.agent_id, t.membership.c.trust).where(
            t.membership.c.id == int(membership_id)
        )
    ).first()
    if row is None:
        return False
    if caller.kind in ("human", "agent") and caller.principal_id in (row.human_id, row.agent_id):
        return True
    # The owner from outside of an agent with trust `outside`, whose removal of it replays
    # (§2.3, §6.2 "An outsider removes their own agent"; review A2884 P2c).
    if _owner_from_outside(conn, row, caller):
        return True
    return _IN_MEMBERS_PROJECT(conn, membership_id, caller)


def _owner_from_outside(conn: Connection, row: Any, caller: Caller) -> bool:
    """The caller is the human, on no bridge, who owns the agent of the membership `row`
    (`agent_id`, `trust`), whose trust is `outside`: what the owner calls of §2.3 check."""
    if row.trust != OUTSIDE or row.agent_id is None:
        return False
    if caller.kind != "human" or caller.bridge is not None or caller.human_id is None:
        return False
    owner = conn.execute(
        select(t.agent_profile.c.owner_id).where(t.agent_profile.c.id == row.agent_id)
    ).scalar()
    return owner is not None and owner == caller.human_id


def _sees_credential_replay(conn: Connection, key: str, caller: Caller) -> bool:
    """A replayed revocation: a member who reads the credentials list (§10), or the owner from
    outside of the agent with trust `outside` it is attached to (review A2884 P2c)."""
    if _CREDENTIAL_IN_PROJECT(conn, key, caller):
        return True
    target = _attachment_named(conn, key)
    return target is not None and _owner_from_outside(conn, target, caller)


idempotency.register("member", load_member_write, _sees_member)


def members_outcome(
    conn: Connection, credential_id: str, membership_ids: list[int], single: bool
) -> idempotency.Outcome:
    """The `200` of an agent's own write outside a project (`PATCH /me`, `POST /me/limit`,
    §5.3 "Per project"): the member view for one project, else `projects`, the member view of
    each membership the write changed. The latter is stored by the credential: a replay
    answers its attachments that are not isolated as they are then (`load_member_set`)."""
    if single:
        [only] = membership_ids
        return idempotency.Outcome(200, "member_self", str(only), load_member(conn, str(only)))
    views = [load_member(conn, str(i)) for i in membership_ids]
    return idempotency.Outcome(200, "member_set", credential_id, {"projects": views})


def _sees_own_attachment(conn: Connection, membership_id: str, caller: Caller) -> bool:
    """A replayed `member_self`: the caller's own attachment in that membership, live and
    not isolated, as the write itself needed. Another attachment that keeps the credential
    authenticated does not let it read a project it is detached from or isolated in. A
    credential revoked since it was authenticated refuses `unauthenticated`, as the write's own
    `attached.recheck` would, not the `not_found` of a lost attachment. The membership's
    project is locked before that check and held through the answer (`attached.held`), so a
    revocation cannot land between the two."""
    if caller.kind != "agent" or caller.credential_id is None or not membership_id.isdigit():
        return False
    project_id = conn.execute(
        select(t.membership.c.project_id).where(t.membership.c.id == int(membership_id))
    ).scalar_one_or_none()
    if project_id is None:
        return False
    attached.held(conn, caller.credential_id, [project_id])
    a, m = t.instance_attachment, t.membership
    found = conn.execute(
        select(a.c.id)
        .join(m, m.c.id == a.c.membership_id)
        .where(
            a.c.credential_id == caller.credential_id,
            a.c.membership_id == int(membership_id),
            a.c.detached_at.is_(None),
            m.c.isolated_since.is_(None),
        )
    ).first()
    return found is not None


idempotency.register("member_self", idempotency.plain(load_member), _sees_own_attachment)


def load_member_set(conn: Connection, credential_id: str) -> dict[str, Any]:
    """The replay of a write in every project: the credential's attachments as they are now,
    and with none live and free left the refusal the request itself would get (§1.5). Their
    projects are locked before the liveness check and held through the answer
    (`attached.free_held`), as the request holds them through its write."""
    free = attached.free_held(conn, credential_id)
    return {"projects": [load_member(conn, str(a.membership_id)) for a in free]}


idempotency.register(
    "member_set",
    idempotency.plain(load_member_set),
    lambda _conn, credential_id, caller: caller.credential_id == credential_id,
)
idempotency.register("credential", idempotency.plain(load_credential), _sees_credential_replay)


def validate_assignment(
    conn: Connection,
    project_id: str,
    *,
    kind: str,
    role: str | None,
    reports_to: str | None,
    areas: list[str] | None,
    capabilities: list[str] | None,
    member: int | None = None,
    trust: str | None = None,
    current: tuple[str, str] = ("member", "coder"),
    keeps_boss: int | None = None,
) -> dict[str, Any]:
    """Columns for trust, role, reports_to, areas, capabilities; `invalid` naming every
    bad field. `member` is the membership being assigned, for the cycle check; None for
    a new one. `current` is its trust and role now, which a field left out keeps;
    `keeps_boss` a boss the member has already, which no depth check refuses."""
    errors: dict[str, str] = {}
    values: dict[str, Any] = {}
    if trust is not None:
        if OUTSIDE in (trust, current[0]):
            # Only the outsider's join gives trust `outside`, and nothing changes it after
            # (§2.3 "Outside"): naming it, or any trust on a member who holds it, is refused.
            errors["trust"] = OUTSIDE
        elif trust not in TRUSTS:
            errors["trust"] = "unknown"
        elif trust == "owner" and kind != "human":
            errors["trust"] = "humans_only"
        values["trust"] = trust
    if role is not None:
        # A project role is read under the project's lock, which `PUT …/roles` holds while it
        # checks what still names a role it removes: no assignment slips past that check.
        project = (
            conn.execute(select(t.project).where(t.project.c.id == project_id)).one()
            if role in ROLES
            else lock_project(conn, project_id)
        )
        base = project_roles.base_of(project, role)  # a project role too (§2.3)
        if base is None:
            errors["role"] = "unknown"
        values["role"] = role
        values["role_base"] = base
    # The proxy holds trust `admin`, the only trust it may hold (§2.3).
    if "role" not in errors and "trust" not in errors:
        new_trust, new_role = values.get("trust", current[0]), values.get("role", current[1])
        if new_role == "proxy" and new_trust != "admin" and (role, trust) != (None, None):
            errors["role"] = "proxy_needs_admin"
    if reports_to is not None:
        if member is not None and current[0] == OUTSIDE:
            # Before the lookup, so that no answer tells who is a member (§2.3 "Outside").
            target = conn.execute(select(t.membership).where(t.membership.c.id == member)).one()
            agent_owners.check_outside_boss(conn, target, reports_to)
        try:
            boss = member_row(conn, project_id, reports_to)
        except ApiError:
            errors["reports_to"] = "not_a_member"
        else:
            values["reports_to"] = boss.id
            if boss.trust == "guest":  # a guest is never a target (§2.3)
                errors["reports_to"] = "guest"
            elif member is not None and member in chain(conn, values["reports_to"]):
                errors["reports_to"] = "cycle"
            elif (
                boss.id != keeps_boss
                and _sets_boss(conn, member, boss.id)
                and not line.fits(conn, project_id, boss.id, member)
            ):
                # Every way that sets a boss checks the depth; a chain that is already
                # longer stays as it is while nobody moves it (§2.3 "Depth").
                errors["reports_to"] = "too_deep"
    if areas is not None:
        if any(not AREA.fullmatch(a) or a.startswith("..") or "/../" in f"/{a}/" for a in areas):
            errors["areas"] = "invalid_path"
        values["areas"] = list(dict.fromkeys(areas))
    if capabilities is not None:
        if any(c not in CAPABILITIES for c in capabilities):
            errors["capabilities"] = "unknown"
        values["capabilities"] = list(dict.fromkeys(capabilities))
    if errors:
        raise invalid(errors)
    if member is not None and current[0] == OUTSIDE:
        # What an outsider's agent keeps holds after its join too, whoever asks (§2.3).
        target = conn.execute(select(t.membership).where(t.membership.c.id == member)).one()
        agent_owners.check_outside_fields(conn, target, values)
    return values


def _sets_boss(conn: Connection, member: int | None, boss: int) -> bool:
    """Whether naming `boss` changes the member's `reports_to`: always for a new one."""
    if member is None:
        return True
    current = conn.execute(
        select(t.membership.c.reports_to).where(t.membership.c.id == member)
    ).scalar()
    return bool(current != boss)


def chain(conn: Connection, membership_id: int) -> set[int]:
    """The member and everyone it reports up to (§6.2)."""
    seen: set[int] = set()
    current: int | None = membership_id
    while current is not None and current not in seen:
        seen.add(current)
        current = conn.execute(
            select(t.membership.c.reports_to).where(
                t.membership.c.id == current, t.membership.c.active.is_(True)
            )
        ).scalar()
    return seen


def owner_only(message: str) -> ApiError:
    return ApiError(403, "forbidden", message, {"reason": "owner_only"})


def _require_owner_for_change(mine: Membership, target: Any, values: dict[str, Any]) -> None:
    """Only a caller with trust `owner` grants trust `owner` or `admin` or the role `proxy`,
    and lowers an owner's trust (§2.3 "The owner's rights")."""
    if mine.trust == "owner":
        return
    trust, role = values.get("trust", target.trust), values.get("role", target.role)
    grants = (trust in ("owner", "admin") and trust != target.trust) or (
        role == "proxy" and role != target.role
    )
    if grants:
        raise owner_only("only an owner grants trust owner or admin, or the role proxy")
    if target.trust == "owner" and trust != "owner":
        raise owner_only("only an owner lowers an owner's trust")


def _owners(conn: Connection, project_id: str) -> int:
    return len(
        conn.execute(
            select(t.membership.c.id).where(
                t.membership.c.project_id == project_id,
                t.membership.c.trust == "owner",
                t.membership.c.active.is_(True),
            )
        ).all()
    )


@router.get("/projects/{owner}/{slug}/members")
@access.outside_read
def list_members(slug: str, request: Request, caller: AnyCaller) -> JSONResponse:
    with engine_of(request).begin() as conn:
        mine = access.reader(conn, caller, slug)
        return JSONResponse(members_body(conn, caller, slug, mine))


def members_body(
    conn: Connection,
    caller: Caller,
    slug: str,
    given: Membership | access.OutsideReader | None = None,
) -> dict[str, Any]:
    """`GET /projects/{owner}/{slug}/members`' answer (§6.2), also the `members` part of
    `GET /bootstrap` (§5.4), which passes no reader (`given`): the caller's membership is read
    here, so an outsider reads no part of it (§2.3)."""
    mine = given if given is not None else membership(conn, caller, slug)
    mine.require("project:read")
    rows = conn.execute(
        select(t.membership).where(
            t.membership.c.project_id == mine.project.id, t.membership.c.active.is_(True)
        )
    ).all()
    admin = mine.may("members:admin")
    outside = access.reads_from_outside(mine)
    # An agent with trust `outside` reads its own row as a member reads its own, every other
    # one as its owner reads it from outside (§2.3 "Outside"); an outsider has no row (-1).
    own = mine.id
    named: set[int] = set()
    pictures: dict[int, str | None] = {}
    if outside:  # the members the public page names, and only those (§2.3)
        people = outside_shown(conn, mine.project.id)
        named = set(people)
        rows = [r for r in rows if r.id in named or r.id == own]
        pictures = outside_pictures(conn, people)
    # An outsider who owns an agent here reads it as any outsider does (§2.3): no details.
    owned: set[str] = set() if outside else _owned_agents(conn, mine)
    views = member_views(
        conn,
        rows,
        briefing=lambda r: admin or r.id == mine.id,
        details=lambda r: admin or r.agent_id in owned,
        links=person_links.Reader(mine.row.human_id if mine.kind == "human" else None),
    )
    by_id = {r.id: v for r, v in zip(rows, views, strict=True)}
    counted = instance_counts.manages(rows, by_id, by_id)
    for member_id, view in by_id.items():
        view["manages"] = counted[member_id]
    if outside:
        views = [
            v if r.id == own else outside_member_view(v, r, named, picture=pictures.get(r.id))
            for r, v in zip(rows, views, strict=True)
        ]
    views.sort(key=lambda v: (v["kind"] != "human", v["handle"]))
    return {"items": views, "next_cursor": None}


@router.get("/projects/{owner}/{slug}/members/{member_id}/briefings")
def list_briefings(slug: str, member_id: str, request: Request, caller: AnyCaller) -> JSONResponse:
    """A member's briefing versions, newest first (§6.2): for the agent's owner, a member
    of the project or not, and for a human with `members:admin`."""
    with engine_of(request).begin() as conn:
        project = namespace.resolve(conn, slug)
        if project is None or caller.kind == "runner":
            raise not_found()
        try:
            target = member_row(conn, project.id, member_id)
        except ApiError:
            target = None
        if target is None or not instances.owns_agent(conn, caller, target):
            mine = membership(conn, caller, slug)  # not_found for a stranger
            if target is None or target.agent_id is None:
                raise not_found()
            if mine.kind != "human" or not mine.may("members:admin"):
                raise forbidden("members:admin", "the agent's owner or an admin reads them")
        return JSONResponse({"items": briefings.history(conn, target.id)})


@router.get("/projects/{owner}/{slug}/members/{member_id}")
@access.outside_read
def get_member(slug: str, member_id: str, request: Request, caller: AnyCaller) -> JSONResponse:
    with engine_of(request).begin() as conn:
        try:
            mine = access.reader(conn, caller, slug)
        except ApiError as missing:
            # The owner of an agent with trust `outside` reads it as a member reads an agent
            # of their own, also where the project is not public (§2.3, "What an outsider
            # reads"; tsk-s80r0zyp5ya3).
            owned = _outside_agent_of(conn, caller, slug, member_id, missing)
            return JSONResponse(member_as_read(conn, owned[0], owned[1]))
        mine.require("project:read")
        row = member_row(conn, mine.project.id, member_id)
        if isinstance(mine, access.OutsideReader) and _owns_outside(conn, caller, row):
            return JSONResponse(member_as_read(conn, mine, row))
        # Its own row an agent with trust `outside` reads as a member does (§2.3 "Outside").
        if isinstance(mine, access.OutsideReader) or (
            access.reads_from_outside(mine) and row.id != mine.id
        ):
            people = outside_shown(conn, mine.project.id)
            if row.id not in people:  # one the public page does not name, as a hidden card
                raise not_found()
            named = set(people)
            reader = mine.principal_id if mine.kind == "human" else None
            view = member_view(conn, row, links=person_links.Reader(reader))
            view["manages"] = instance_counts.for_member(conn, row, among=named)
            picture = outside_pictures(conn, {row.id: people[row.id]})[row.id]
            return JSONResponse(outside_member_view(view, row, named, picture=picture))
        return JSONResponse(member_as_read(conn, mine, row))


def _owns_outside(conn: Connection, caller: Caller, row: Any) -> bool:
    """The caller is the human who owns the agent member `row`, whose trust is `outside`."""
    return bool(row.trust == OUTSIDE and instances.owns_agent(conn, caller, row))


def _outside_agent_of(
    conn: Connection,
    caller: Caller,
    slug: str,
    member_id: str,
    missing: ApiError,
    *,
    removed: bool = False,
) -> tuple[access.OutsideOwner, Any]:
    """Once the caller's membership was not found (`missing`): the caller as an
    `access.OutsideOwner` and the agent member `member_id` names, when it has trust `outside`
    and the caller owns it (§2.3, "What an outsider reads": the calls such an owner keeps,
    tsk-s80r0zyp5ya3); `removed` reads a removed membership too, for a repeated `DELETE`.
    Otherwise `missing` again, as before."""
    if missing.code != "not_found" or caller.kind != "human" or caller.bridge is not None:
        raise missing
    project = namespace.resolve(conn, slug)
    if project is None or caller.human_id is None:
        raise missing
    try:
        row = (member_row_or_removed if removed else member_row)(conn, project.id, member_id)
    except ApiError:
        raise missing from None
    if not _owns_outside(conn, caller, row):
        raise missing
    human = str(caller.human_id)
    return access.OutsideOwner(project, human, access.OutsideRow(human)), row


# The keys of a member view an outsider reads (§2.3), an allow-list as the project's
# (`projects.OUTSIDE_PROJECT_KEYS`): a key the view gains later stays hidden from outside
# until it is named here. Who the member is and where it stands in the project, as the public
# Team and Organisation pages show them (§16.9); never a sign of presence or isolation
# (`presence`, `last_seen_at`, `availability`, `paused`, `session`, `instances`, `covered_by`,
# `covering`), nor a field only an admin, the member itself or an agent's owner reads, nor
# the agent's working set-up (`harness`, `model`, `team`, `placements`, `bridges`, …).
OUTSIDE_MEMBER_KEYS = (
    "id",  # the member's principal, as every card and history names it
    "kind",  # human or agent
    "handle",  # the name the public page shows
    "name",  # an agent's global name, `owner/handle` (§6.3)
    "display_name",  # as the public page shows it
    "avatar_url",  # the picture the public page shows (`outside_pictures`), not `avatars.url_of`
    "deleted",  # a deleted account's shape (§2.9)
    "owner_id",  # an agent's owner, whom the agent's public page is under (§16.9)
    "trust",  # the member's standing, as the Organisation page shows it
    "role",  # as the Team page shows it
    "role_base",  # the built-in role a custom one is based on (§2.3)
    "reports_to",  # the organisation chart's edge (§16.9 Organisation)
    "cross_owner",  # whether that edge crosses owners (§6.2 "The marker")
    "areas",  # what the member looks after (§6.2)
    "capabilities",  # what the member can do (§6.2)
    "expert_for",  # an expert's subject (§2.3 "The expert")
    "expert_sources",  # an expert's sources (§2.3 "The expert")
    "org_owner",  # a human who owns the organisation that owns the project (§6.26)
    "website",  # a human's links, as `links_visible` admits the reader (§16.9)
    "social",
    "joined_at",  # when the member joined
    "manages",  # how many members and instances stand behind it (`OUTSIDE_COUNT_KEYS`)
)
OUTSIDE_COUNT_KEYS = ("members", "instances")  # of `manages.direct` and `manages.total`


def outside_shown(conn: Connection, project_id: str) -> dict[int, Any]:
    """The members an outsider reads, by membership id: those the public page names (§16.9,
    `public_members.members`), so never an isolated member nor one under a hold of
    moderation or whose account is not served."""
    from maity_hub import public_members  # the public pages' modules, as `access` reads

    people = public_members.members(conn, project_id)
    return {membership_id: person for membership_id, person in people.items() if person.shown}


def outside_pictures(conn: Connection, shown: dict[int, Any]) -> dict[int, str | None]:
    """The picture of each member an outsider reads, by membership id: the one the public page
    shows (`public_members.shown_pictures`), null while a person's `public_profile` is
    off. One read for the page."""
    from maity_hub import public_members

    pictures = public_members.shown_pictures(conn, shown)
    return {membership_id: pictures.get(p.principal) for membership_id, p in shown.items()}


def outside_member_view(
    view: dict[str, Any], row: Any, named: set[int], *, picture: str | None
) -> dict[str, Any]:
    """A member view as an outsider reads it (§2.3): `OUTSIDE_MEMBER_KEYS` alone, `avatar_url`
    the picture the public page shows (`picture`), `manages` with `OUTSIDE_COUNT_KEYS` alone,
    and no edge to a member the outsider does not read (`named`)."""
    shown: dict[str, Any] = {key: view[key] for key in OUTSIDE_MEMBER_KEYS if key in view}
    shown["avatar_url"] = picture
    if isinstance(shown.get("manages"), dict):
        shown["manages"] = {
            part: {key: counts[key] for key in OUTSIDE_COUNT_KEYS if key in counts}
            for part, counts in shown["manages"].items()
            if part in ("direct", "total") and isinstance(counts, dict)
        }
    if row.reports_to is not None and row.reports_to not in named:
        shown["reports_to"], shown["cross_owner"] = None, False
    return shown


def _owned_agents(conn: Connection, mine: Any) -> set[str]:
    """The agent profiles a human caller owns: their members' `owner` and
    `credentials` are theirs to see (§6.2)."""
    if mine.kind != "human":
        return set()
    return set(
        conn.execute(
            select(t.agent_profile.c.id).where(t.agent_profile.c.owner_id == mine.principal_id)
        ).scalars()
    )


@dataclass(frozen=True)
class Change:
    """Who makes a membership change and how it is recorded: the event's actor, the
    principal a pause names as `by`, the human on whose authority credentials are
    revoked (the approver of an agent's change, §2.3 ᵃ), and the audit columns."""

    project: Any
    actor: Actor
    by: str
    approver: str
    credential_id: str | None
    via: str | None
    # A pause it sets is a manager's under `line:lead` (§2.3 "The manager", §5.3).
    line: bool = False


def change_of(mine: Membership, caller: Caller, *, line: bool = False) -> Change:
    return Change(
        mine.project,
        caller.actor(mine.id),
        mine.principal_id,
        mine.principal_id,
        caller.credential_id,
        caller.via,
        line,
    )


def _cards_on_the_way(conn: Connection, target: Any) -> bool:
    """Whether the member holds a card or is assigned an open one, is the receiver of an
    open takeover (§6.19), has cards out with a substitute that a cover's end gives back to
    it, or is the substitute of a running cover, to which area routing hands new cards
    (§6.12, `cover.routed`)."""
    from maity_hub import cover, takeovers

    if conn.execute(select(t.card.c.id).where(cards.open_claims(target.id)).limit(1)).first():
        return True
    if conn.execute(
        select(t.card.c.id)
        .where(t.card.c.assigned_to == target.id, t.card.c.status.not_in(cards.CLOSED))
        .limit(1)
    ).first():
        return True
    if conn.execute(
        select(t.membership.c.id)
        .where(
            t.membership.c.project_id == target.project_id,
            t.membership.c.active.is_(True),
            t.membership.c.cover_state == "covered",
            t.membership.c.cover_by == target.id,
        )
        .limit(1)
    ).first():
        return True
    if conn.execute(
        select(t.takeover.c.id)
        .where(t.takeover.c.to_member == target.id, t.takeover.c.status.in_(takeovers.OPEN))
        .limit(1)
    ).first():
        return True
    if target.cover_state != "covered" or target.cover_since is None:
        return False
    # Only what the running cover's end would give back (`cover.gives_back`): a card the
    # substitute touched, one closed since, or one no longer with the substitute stays where
    # it is (§2.3, §6.12).
    principal, since = str(target.agent_id or target.human_id), clock.rfc3339(target.cover_since)
    members_by_principal = {
        str(m.agent_id or m.human_id): m.id
        for m in conn.execute(
            select(t.membership).where(t.membership.c.project_id == target.project_id)
        )
    }
    for card in conn.execute(
        select(t.card).where(t.card.c.project_id == target.project_id, t.card.c.cover.isnot(None))
    ):
        if card.cover.get("for") != principal or card.cover.get("since") != since:
            continue
        if cover.gives_back(card, members_by_principal.get(card.cover["by"])):
            return True
    return False


def _check_no_cards_for_expert(conn: Connection, target: Any, role: Any) -> None:
    """An expert takes no cards (§2.3 "The expert"): what the member holds or is assigned,
    what an open takeover would move to it, what a cover would give back to it and a cover
    it runs as substitute are settled first.
    Checked when the PATCH arrives and again when a deferred change is written, each time
    under the project lock that every writer of `claim_holder`/`assigned_to` holds when it
    reads the receiver (`tasks._locked`, `cover`, `takeovers.transfer`): a claim in flight
    either commits first and is seen here, or waits and reads the new role."""
    if role != "expert" or target.role == "expert":
        return
    lock_project(conn, target.project_id)
    if _cards_on_the_way(conn, target):
        raise ApiError(
            409,
            "conflict",
            "the member holds cards or has cards on the way to it; settle them before the "
            "role is expert",
            {"reason": "holds_cards"},
        )


def apply_patch(
    conn: Connection,
    change: Change,
    target: Any,
    values: dict[str, Any],
    pause: tuple[bool, str | None],
    *,
    instance: str | None = None,
    line_consent: bool = False,
) -> dict[str, Any]:
    """Write a membership change and announce it; `pause` is (given, reason), for one
    agent instance when `instance` names it. Returns the changed columns with their old
    values, for `member_changed_by_agent`."""
    if "role" in values:
        # The project lock the expert-field PATCH takes too (`_expert_fields`), and the row
        # as it is now: a field written after this request read the member is cleared with
        # the role, and a field PATCH waiting at the lock reads the new role (§6.2).
        lock_project(conn, target.project_id)
        target = conn.execute(select(t.membership).where(t.membership.c.id == target.id)).one()
    # Again as the change is written, after any consent: an outsider's agent keeps no areas or
    # capabilities and reports to its owner or nobody (§2.3 "Outside").
    agent_owners.check_outside_fields(conn, target, values)
    if values.get("role", "expert") not in EXPERT_FIELD_ROLES:
        # The fields belong to the expert and the steward: a change between the two keeps
        # them, any other role has none (§6.2).
        values = {**values, "expert_for": None, "expert_sources": None}
    changed = {k: v for k, v in values.items() if getattr(target, k) != v}
    if line_consent and "reports_to" in values and not target.line_consent:
        # The edge is already there and the go now names the manager's rights for it (§6.2).
        changed["line_consent"] = True
    _check_no_cards_for_expert(conn, target, changed.get("role"))
    old = {k: getattr(target, k) for k in changed}
    member_id = principal_id(conn, target.id)
    assert member_id is not None
    # A guest raised may enter the restricted-access set, it and its listed agents (§6.1).
    raised = "trust" in changed and target.trust == restricted.GUEST
    in_set_before = restricted.resolve(conn, change.project) if raised else None
    # A role change is one of `role` or `role_base`: a project role that kept a built-in role's
    # name and the built-in role share the name, and a move between them changes only the base
    # (§2.3 "Marketing").
    role_changed = bool({"trust", "role", "role_base"} & changed.keys())
    if role_changed:
        # A signature that stopped counting before this change goes first, so that a
        # raise never brings it back (§6.4); the one this change ends goes below.
        cards.drop_signatures(conn, change.project.id, member_id, change.actor)
        from maity_hub import briefing_firewall

        # A held guide or role briefing was the old trust's or role's text (§6.28): it ends,
        # with its open request, and the new one's layers apply.
        briefing_firewall.release(
            conn, target.id, change.actor, layers=briefing_firewall.ROLE_LAYERS
        )
    if changed:
        columns = {k: v for k, v in changed.items() if k != "briefing"}
        if "reports_to" in changed:
            # A consent for a manager's rights names the edge it was given for (§6.2).
            columns["line_consent"] = line_consent
        conn.execute(
            update(t.membership)
            .where(t.membership.c.id == target.id)
            .values(**columns, changed_by_credential=change.credential_id, changed_via=change.via)
        )
        if "briefing" in changed:
            # A new version, by whoever wrote it (§6.2); its text is never in an event.
            briefings.record(conn, target.id, changed["briefing"], change.by, clock.now())
        row = conn.execute(select(t.membership).where(t.membership.c.id == target.id)).one()
        view = member_view(conn, row)  # to everyone: never the briefing
        view["changed"] = sorted(changed)  # names only: `wakes` reads it (§8.2)
        if "briefing" in changed:
            view["briefing_version"] = row.briefing_version
        if role_changed or "areas" in changed:
            # The member's role brief is part of the rules: a bump (§6.9).
            rules.bump(
                conn,
                change.project,
                "member_updated",
                ["all"],
                view,
                actor=change.actor,
                subject=("member", member_id),
            )
        else:
            emit(
                conn,
                change.project.id,
                "member_updated",
                ["all"],
                view,
                actor=change.actor,
                subject=("member", member_id),
            )
        if in_set_before is not None:
            restricted.entered(
                conn,
                change.project.id,
                in_set_before,
                "trust_raised",
                (
                    restricted.person(conn, change.actor.membership_id)
                    if change.actor.membership_id is not None
                    else "hub"
                ),
                change.actor,
            )
        if "trust" in changed:
            # A trust raised to admin or owner is told to the project's owners and the
            # agent's owner, never to who made or approved it (§18.1).
            security_events.trust_raised(
                conn, change.project.id, row, target.trust, [change.by, change.approver]
            )
        if "reports_to" in changed:
            line.edge_ended(conn, change, target)
        # Trust guest ends a manager's rights as losing the role does: the consents go
        # for good, a later return to member does not bring them back (§6.2).
        held = target.role == "manager" and target.trust != "guest"
        if held and not (row.role == "manager" and row.trust != "guest"):
            line.manager_lost(conn, change, target)
        if ("role" in changed or "role_base" in changed) and row.agent_id is not None:
            # A proxy carries and is carried by no bridge; a role the limits across owners
            # exclude ends those connections (§2.3, "Ending on its own").
            bridges.after_role_change(conn, change.project, row, change.actor)
        if role_changed:
            # A signature counts while its signer may give it (§6.4): gone with the scope.
            cards.drop_signatures(
                conn, change.project.id, row.agent_id or row.human_id, change.actor
            )
            # A seat the new trust or role may not hold goes as at a removal (§2.3, §6.2).
            seats.demoted(conn, change.project.id, row, change.actor)
        if "trust" in changed and row.trust == restricted.GUEST:
            # A guest holds and takes no cards (§2.3): its claims go back to the board and
            # its open takeovers end, as on an isolation (§6.2, §6.19).
            released = isolation.release_claims(conn, target.id)
            takeovers.membership_removed(conn, target.id, change.actor)
            isolation.tell_released(conn, released, change.actor, change.project)
    given, reason = pause
    if given:
        if target.agent_id is None:
            # A human's absence is the project's `absence` (§6.1, §5.3).
            raise invalid({"paused": "agents_only"}, "paused is for agent members")
        row = conn.execute(select(t.membership).where(t.membership.c.id == target.id)).one()
        set_paused(conn, change, row, reason, instance=instance)
    return old


@router.patch(
    "/projects/{owner}/{slug}/members/{member_id}",
    dependencies=[Depends(_reject_foreign_tokens)],
)
def patch_member(
    slug: str, member_id: str, body: MemberPatch, request: Request, caller: AnyCaller
) -> JSONResponse:
    given = body.model_fields_set

    def action(conn: Connection) -> idempotency.Outcome:
        _refuse_outside_target(conn, caller, slug, member_id)  # again, inside the call
        # Again inside the call, before `dormant` returns and before a policy error: the
        # raw tokens, in case the target is foreign only as the call runs.
        if _awaits_owner_consent(conn, caller, slug, member_id):
            foreign_agent.reject_tokens(request.scope["state"].get("body", b""))
        if "team" in given:
            # The rulebook is the agent's owner's alone, member or not (§6.18): its own
            # path, before the member check, and never mixed with an admin's fields. An
            # agent learns it is a human's call before anything else (§2.3).
            if caller.kind != "human":
                raise instances.humans_only()
            if given != {"team"}:
                raise invalid({"team": "alone"}, "set team on its own")
            target, reader = instances.patch_team(conn, caller, slug, member_id, body.team)
            if reader is None:
                # An owner outside the project sees nothing of it (§1.3): no body.
                return idempotency.Outcome(204, None, None, {})
            return _patched(conn, caller, slug, target.id)
        if "owner_preferences" in given:
            return _owner_preferences(conn, caller, slug, member_id, body, given)
        if "discuss_first" in given:
            return _discuss_first(conn, caller, slug, member_id, body, given)
        if given & {"subagents", "subagents_language"}:
            return _subagents(conn, caller, slug, member_id, body, given)
        if given & EXPERT_FIELDS:
            return _expert_fields(conn, caller, slug, member_id, body, given)
        if "dormant" in given:
            return _dormant(conn, caller, slug, member_id, body, given)
        lifted = _owner_lifts_line_pause(conn, caller, slug, member_id, body, given)
        if lifted is not None:
            return lifted
        moved = _owner_sets_reports_to(conn, caller, slug, member_id, body, given)
        if moved is not None:
            return moved
        recast = _owner_sets_role(conn, caller, slug, member_id, body, given)
        if recast is not None:
            return recast
        mine = membership(conn, caller, slug)
        agent_admin = mine.kind == "agent" and in_admin_team(mine.trust, mine.role)
        target = member_row(conn, mine.project.id, member_id)
        if mine.kind == "agent" and target.agent_id is None:  # whatever the agent's role
            raise humans_only("an agent never changes a human's membership")
        if "availability_policy" in given:
            _policy_humans_only(conn, mine, caller, target, body.availability_policy)
        own_policy = given == {"availability_policy"} and target.id == mine.id
        # A manager without members:admin acts on its reach alone (§2.3 "The manager").
        line_lead = not agent_admin and not mine.may("members:admin") and mine.may("line:lead")
        if line_lead and not (own_policy and mine.kind == "human"):
            target = line.check_patch(conn, mine, target, body, given)
        elif not agent_admin and not (own_policy and mine.kind == "human"):
            # A human sets their own policy without members:admin (§6.12).
            mine.require("members:admin")
        if agent_admin:
            admin_agents.check_patch(mine, target, body, given)
        new_policy = None
        if "availability_policy" in given:
            new_policy = _availability_policy(conn, mine, target, body.availability_policy)
        kind = "agent" if target.agent_id else "human"
        if body.reports_to is not None:
            # Two PATCHes naming each other must not both pass the cycle check.
            lock_project(conn, mine.project.id)
        values = validate_assignment(
            conn,
            mine.project.id,
            kind=kind,
            role=body.role,
            reports_to=body.reports_to,
            areas=body.areas,
            capabilities=body.capabilities,
            member=target.id,
            trust=body.trust,
            current=(target.trust, target.role),
        )
        if "reports_to" in given and body.reports_to is None:
            values["reports_to"] = None
        if "briefing" in given:
            values["briefing"] = body.briefing or None
        if new_policy is not None and new_policy != availability.policy_of(target):
            values["availability_policy"] = new_policy
        agent_owners.check_assignment(conn, mine.project, target, values)  # outsiders (§6.2)
        _require_owner_for_change(mine, target, values)
        demotes = values.get("trust", "owner") != "owner" and target.trust == "owner"
        if demotes and _owners(conn, mine.project.id) <= 1:
            raise invalid({"trust": "last_owner"}, "the last owner cannot be demoted")
        if demotes and target.human_id is not None:  # the namespace owner stays (§6.25)
            namespace.namespace_owner_of(conn, target.human_id, [mine.project.id])
        if "instance" in given and ("paused" not in given or body.paused is not None):
            raise invalid({"instance": "paused_only"}, "instance goes with paused: null")
        pause = ("paused" in given, body.paused.reason if body.paused else None)
        # One agent instance's pause instead of the membership's (§5.3).
        instance = (body.paused.instance if body.paused else body.instance) if pause[0] else None
        if instance is not None:
            if target.agent_id is None:
                raise invalid({"paused": "agents_only"}, "paused is for agent members")
            held = instances.require_active(conn, target, instance, "instance")
            if agent_admin:
                admin_agents.check_instance_pause(held, mine.principal_id, pause[1] is None)
        if "reports_to" in given:
            cross_owner.check_may_supersede(conn, mine, target.id)
        # Before any consent request: a go could not write it while cards are on the way.
        _check_no_cards_for_expert(conn, target, values.get("role"))
        if line_lead and line.needs_consent(mine.project, target, values, pause):
            # The whole PATCH waits for a human's go, as under ᵃ (§2.3 "The manager").
            request_id = line.propose(
                conn,
                mine,
                caller,
                target,
                {"values": values, "pause": pause, "instance": instance},
            )
            return idempotency.Outcome(202, "request", request_id, _request(conn, request_id))
        if agent_admin and admin_agents.needs_consent(conn, mine, target, values, pause):
            # The whole PATCH waits for the owner's go (§2.3 ᵃ).
            request_id = admin_agents.propose(
                conn,
                mine,
                caller,
                target,
                {"action": "patch", "values": values, "pause": pause, "instance": instance},
            )
            return idempotency.Outcome(202, "request", request_id, _request(conn, request_id))
        change = change_of(mine, caller, line=line_lead)
        asked: list[str] | None = None
        consent_id: str | None = None
        cross_boss = None
        if "reports_to" in given and body.reports_to is not None:
            named = member_row(conn, mine.project.id, body.reports_to)
            if cross_owner.owners(conn, target, named) is not None:
                cross_boss = named
        if not line_lead and foreign_agent.is_foreign(conn, mine.row, target):
            # Another owner's agent: these fields, and a `reports_to` that stays inside
            # its owner, wait for that owner (§6.2). A cross-owner edge stays the pair.
            # A further PATCH ends the open request and files a new one for the fields it names.
            foreign_agent.withdraw_open(conn, target.id, change.actor, "superseded")
            held = foreign_agent.for_consent(values, cross_reports_to=cross_boss is not None)
            consent_id = foreign_agent.file(
                conn, mine.project, mine, caller, target, held, pause, instance
            )
            if consent_id is not None:
                values = foreign_agent.without_consent(values, held)
                pause, instance = (False, None), None
        if "reports_to" in given:
            # §6.2 "Pending": a further PATCH of `reports_to` ends every open consent request
            # of the member (who may do so is checked above).
            cross_owner.withdraw_open(conn, target.id, change.actor, "superseded")
            if cross_boss is not None:
                # The edge waits for both owners and is not also a field of the owner's
                # request. The other fields wait with that request when the caller must.
                values = {k: v for k, v in values.items() if k != "reports_to"}
                asked = cross_owner.file(conn, mine.project, mine, caller, target, cross_boss)
        old = apply_patch(conn, change, target, values, pause, instance=instance)
        for field in ("trust", "role"):
            if agent_admin and field in old:
                admin_agents.announce(conn, change, target, field, old[field], values[field])
        if consent_id is not None:
            if asked:
                foreign_agent.remember_pair(conn, consent_id, asked)
            return idempotency.Outcome(
                202, "member_patch", consent_id, _member_patch_answer(conn, consent_id)
            )
        if asked:
            return idempotency.Outcome(202, "request", asked[0], _request(conn, asked[0]))
        return _patched(conn, caller, slug, target.id)

    return idempotency.run(engine_of(request), request, caller, action)


def _dormant(
    conn: Connection, caller: Caller, slug: str, member_id: str, body: Any, given: set[str]
) -> idempotency.Outcome:
    """`{"dormant", "instance"}` alone (§6.17): the agent's owner, member or not, or a human
    with `members:admin`; for another owner's agent the change waits for its owner. An
    agent never sets it through here (its own instance rests through `PATCH /me`)."""
    if caller.kind != "human":
        raise humans_only("an instance rests through PATCH /me, and only the owner sets another")
    if given - {"dormant", "instance"}:
        raise invalid({"dormant": "alone"}, "set dormant and instance on their own")
    target, reader, asked = instances.patch_dormant(
        conn, caller, slug, member_id, body.dormant, body.instance
    )
    if asked is not None:
        return idempotency.Outcome(202, "request", asked, _request(conn, asked))
    if reader is None:
        return idempotency.Outcome(204, None, None, {})  # nothing of the project (§1.3)
    return _patched(conn, caller, slug, target.id)


def _owner_lifts_line_pause(
    conn: Connection, caller: Caller, slug: str, member_id: str, body: Any, given: set[str]
) -> idempotency.Outcome | None:
    """The agent's owner lifts a pause a manager set, member of the project or not and
    without members:admin (§2.3 "The manager", §5.3). None when the call is not that:
    the ordinary rules then decide."""
    if caller.kind != "human" or "paused" not in given or body.paused is not None:
        return None
    if not given <= {"paused", "instance"}:
        return None
    project = namespace.resolve(conn, slug)
    if project is None:
        return None
    try:
        target = member_row(conn, project.id, member_id)
    except ApiError:
        return None
    if not instances.owns_agent(conn, caller, target):
        return None
    row = target
    if body.instance is not None:
        row = instances.require_active(conn, target, body.instance, "instance")
    if row.paused_since is None or not row.paused_line:
        return None
    try:
        reader: Membership | None = membership(conn, caller, slug)
    except ApiError:
        reader = None
    if reader is not None and reader.may("members:admin"):
        return None  # the admin's own path, with its answer
    change = Change(
        project,
        line.owner_actor(caller, reader.id if reader else None),
        caller.principal_id,
        caller.principal_id,
        caller.credential_id,
        caller.via,
    )
    set_paused(conn, change, target, None, instance=body.instance)
    if reader is None:
        return idempotency.Outcome(204, None, None, {})  # nothing of the project (§1.3)
    return _patched(conn, caller, slug, target.id)


def _owner_sets_role(
    conn: Connection, caller: Caller, slug: str, member_id: str, body: Any, given: set[str]
) -> idempotency.Outcome | None:
    """The agent's owner changes its role without members:admin (§3.1, "The owner changes
    the role"): `role` alone, while the owner could create a join for the agent now (the
    check `subagents` uses), to a role a member join could give. None when the call is not
    that: the ordinary rules then decide, `members:admin` for every other field included.
    The owner outside the project, or no longer within the join rule, is told `join_rule`."""
    if caller.kind != "human" or given != {"role"} or body.role is None:
        return None
    project = namespace.resolve(conn, slug)
    if project is None:
        return None
    try:
        target = member_row(conn, project.id, member_id)
    except ApiError:
        return None
    if not instances.owns_agent(conn, caller, target):
        return None
    refused = ApiError(
        403, "forbidden", "only whoever may let the agent join", {"reason": "join_rule"}
    )
    try:
        mine = membership(conn, caller, slug)
    except ApiError:
        raise refused from None
    if mine.may("members:admin"):
        return None  # the admin's own path, with its checks and answer
    owner_id = conn.execute(
        select(t.agent_profile.c.owner_id).where(t.agent_profile.c.id == target.agent_id)
    ).scalar()
    if not subagents.may_configure(mine, target, owner_id):
        raise refused
    from maity_hub.routes import joins  # the join rules live with the joins

    base = project_roles.base_of(mine.project, body.role)
    if base is not None and base not in MEMBER_RULE_ROLES:
        raise joins.member_join_limit("role")  # a project lacking it: `invalid`, below
    values = validate_assignment(
        conn,
        mine.project.id,
        kind="agent",
        role=body.role,
        reports_to=None,
        areas=None,
        capabilities=None,
        member=target.id,
        current=(target.trust, target.role),
    )
    # The base again as read under the project's lock: a project role created on `ops`, or
    # moved there, since the read above is refused the same way, never stored.
    if values["role_base"] not in MEMBER_RULE_ROLES:
        raise joins.member_join_limit("role")
    agent_owners.check_assignment(conn, mine.project, target, values)
    apply_patch(conn, change_of(mine, caller), target, values, (False, None))
    return _patched(conn, caller, slug, target.id)


def _owner_sets_reports_to(
    conn: Connection, caller: Caller, slug: str, member_id: str, body: Any, given: set[str]
) -> idempotency.Outcome | None:
    """The agent's owner sets its `reports_to`, member of the project or not and without
    members:admin (§2.3): to nobody or to a member they own (themselves or another of their
    agents) at once, to any other member as a cross-owner edge that waits for the boss's side
    (§6.2, "Own consent"). None when the call is not that: the ordinary rules then decide.
    The checks and the effects are an admin's: guest, cycle, depth, the line consent that ends,
    `member_updated`."""
    if caller.kind != "human" or given != {"reports_to"}:
        return None
    project = namespace.resolve(conn, slug)
    if project is None:
        return None
    try:
        target = member_row(conn, project.id, member_id)
    except ApiError:
        return None
    if not instances.owns_agent(conn, caller, target):
        return None
    try:
        reader: Membership | None = membership(conn, caller, slug)
    except ApiError:
        reader = None
    if reader is not None and reader.may("members:admin"):
        return None  # the admin's own path
    boss = body.reports_to
    if boss is not None:
        lock_project(conn, project.id)  # two PATCHes naming each other must not both pass
    values = validate_assignment(
        conn,
        project.id,
        kind="agent",
        role=None,
        reports_to=boss,
        areas=None,
        capabilities=None,
        member=target.id,
        current=(target.trust, target.role),
    )
    if boss is None:
        values["reports_to"] = None
    change = Change(
        project,
        line.owner_actor(caller, reader.id if reader else None),
        caller.principal_id,
        caller.principal_id,
        caller.credential_id,
        caller.via,
    )
    # A further PATCH of `reports_to` ends the open consent requests of the member (§6.2).
    cross_owner.withdraw_open(conn, target.id, change.actor, "superseded")
    if boss is not None and not _owns_member(conn, caller, project.id, boss):
        asked = cross_owner.file(
            conn, project, reader, caller, target, member_row(conn, project.id, boss)
        )
        if asked:
            return idempotency.Outcome(202, "request", asked[0], _request(conn, asked[0]))
    apply_patch(conn, change, target, values, (False, None))
    if reader is None:
        return idempotency.Outcome(204, None, None, {})  # nothing of the project (§1.3)
    return _patched(conn, caller, slug, target.id)


def _owns_member(conn: Connection, caller: Caller, project_id: str, principal: str) -> bool:
    """Whether `principal` is the caller themselves, or an agent of theirs in the project."""
    if principal == caller.human_id:
        return True
    try:
        row = member_row(conn, project_id, principal)
    except ApiError:
        return False
    return instances.owns_agent(conn, caller, row)


def _owner_preferences(
    conn: Connection, caller: Caller, slug: str, member_id: str, body: Any, given: set[str]
) -> idempotency.Outcome:
    """Give an agent its owner's preferences, or take them back (§19.4): the profile's
    owner and nobody else, member of the project or not, as `team` is (§6.18). A live
    reference: the flag, never a copy of the text."""
    if caller.kind != "human":
        raise instances.humans_only()
    if given != {"owner_preferences"} or body.owner_preferences is None:
        raise invalid({"owner_preferences": "alone"}, "set owner_preferences on its own")
    target, reader = instances.team_target(conn, caller, slug, member_id)
    conn.execute(
        update(t.membership)
        .where(t.membership.c.id == target.id)
        .values(owner_preferences=body.owner_preferences)
    )
    row = conn.execute(select(t.membership).where(t.membership.c.id == target.id)).one()
    if reader is None:
        return idempotency.Outcome(204, None, None, {})
    return _patched(conn, caller, slug, row.id)


def _discuss_first(
    conn: Connection, caller: Caller, slug: str, member_id: str, body: Any, given: set[str]
) -> idempotency.Outcome:
    """The owner's override of their "discuss first" preference for one agent (§19.4): `true`,
    `false`, or `null` to follow the preference again; set alone, by the profile's owner and
    nobody else, member of the project or not, as `owner_preferences` is."""
    if caller.kind != "human":
        raise instances.humans_only()
    if given != {"discuss_first"}:
        raise invalid({"discuss_first": "alone"}, "set discuss_first on its own")
    target, reader = instances.team_target(conn, caller, slug, member_id)
    conn.execute(
        update(t.membership)
        .where(t.membership.c.id == target.id)
        .values(discuss_first=body.discuss_first)
    )
    if reader is None:
        return idempotency.Outcome(204, None, None, {})
    return _patched(conn, caller, slug, target.id)


def _expert_fields(
    conn: Connection, caller: Caller, slug: str, member_id: str, body: Any, given: set[str]
) -> idempotency.Outcome:
    """An expert's `expert_for` and `expert_sources` (§2.3 "The expert", §6.2): set on their
    own, by a human member who owns the agent profile or holds `members:admin`, or by an
    admin agent within ᵃ, and only on a member whose role is `expert` or `steward` (§2.3
    "The steward"). They name what the expert answers about; no consent waits for them, as
    they give the member no right."""
    if not given <= EXPERT_FIELDS:
        raise invalid({key: "alone" for key in sorted(given & EXPERT_FIELDS)}, "set them alone")
    mine = membership(conn, caller, slug)
    target = member_row(conn, mine.project.id, member_id)
    agent_admin = mine.kind == "agent" and in_admin_team(mine.trust, mine.role)
    if mine.kind == "agent" and not agent_admin:
        raise forbidden("members:admin")
    if mine.kind == "human" and not instances.owns_agent(conn, caller, target):
        mine.require("members:admin")
    # Under the project lock a role change takes too: the role read here is the one written.
    lock_project(conn, mine.project.id)
    target = member_row(conn, mine.project.id, member_id)
    if agent_admin:
        admin_agents.check_target(mine, target)  # an agent member, not itself (ᵃ)
    if target.role not in EXPERT_FIELD_ROLES:  # the expert's and the steward's (§6.2)
        raise invalid(
            {key: "expert_only" for key in sorted(given)},
            "only an expert or a steward has these fields",
        )
    values: dict[str, Any] = {}
    if "expert_for" in given:
        text = " ".join((body.expert_for or "").split())  # plain text, one line
        values["expert_for"] = text or None
    if "expert_sources" in given:
        sources = body.expert_sources or []
        if any(not AREA.fullmatch(p) or p.startswith("..") or "/../" in f"/{p}/" for p in sources):
            raise invalid({"expert_sources": "invalid_path"}, "a source is a repository path")
        values["expert_sources"] = list(dict.fromkeys(sources)) or None
    apply_patch(conn, change_of(mine, caller), target, values, (False, None))
    return _patched(conn, caller, slug, target.id)


def _subagents(
    conn: Connection, caller: Caller, slug: str, member_id: str, body: Any, given: set[str]
) -> idempotency.Outcome:
    """Switch the owner's subagent instruction or change its language (§3.1, "Who changes
    it"): a caller who could create a join for the agent now, else `join_rule`; an agent
    never."""
    if caller.kind != "human":
        raise humans_only("only a human sets the subagent instruction")
    if not given <= {"subagents", "subagents_language"}:
        raise invalid({"subagents": "alone"}, "set subagents on its own")
    # Either field, when sent, is a value: `null` is no way to leave one out.
    nulls = {
        key: kind
        for key, kind in (("subagents", "bool_type"), ("subagents_language", "string_type"))
        if key in given and getattr(body, key) is None
    }
    if nulls:
        raise invalid(nulls, "subagents is true or false, subagents_language a language")
    refused = ApiError(
        403, "forbidden", "only whoever may let the agent join", {"reason": "join_rule"}
    )
    # The agent's owner may be outside the project: told `join_rule`, as the join would
    # tell them; to anyone else who is no member the project does not exist (§2.3).
    project = namespace.resolve(conn, slug)
    if project is None:
        raise not_found()
    try:
        target = member_row(conn, project.id, member_id)
    except ApiError:
        target = None
    if target is not None and instances.owns_agent(conn, caller, target):
        try:
            mine = membership(conn, caller, slug)
        except ApiError:
            raise refused from None
    else:
        mine = membership(conn, caller, slug)
        if target is None:
            raise not_found()
    if target.agent_id is None:
        raise invalid({"subagents": "agents_only"}, "an agent's setting")
    owner_id = conn.execute(
        select(t.agent_profile.c.owner_id).where(t.agent_profile.c.id == target.agent_id)
    ).scalar()
    if not subagents.may_configure(mine, target, owner_id):
        raise refused
    # A language sent is checked even where the instruction goes off and keeps none.
    asked = (
        subagents.language_of(conn, body.subagents_language, caller.principal_id)
        if body.subagents_language is not None
        else None
    )
    on = bool(target.subagents) if body.subagents is None else body.subagents
    if on:
        language = (
            asked
            or (target.subagents_language if target.subagents else None)
            or subagents.language_of(conn, None, caller.principal_id)
        )
        values = {
            "subagents": True,
            "subagents_language": language,
            "subagents_by": mine.principal_id,
        }
    else:
        values = {"subagents": False, "subagents_language": None, "subagents_by": None}
    changed = sorted(
        key for key in ("subagents", "subagents_language") if getattr(target, key) != values[key]
    )
    conn.execute(update(t.membership).where(t.membership.c.id == target.id).values(**values))
    row = conn.execute(select(t.membership).where(t.membership.c.id == target.id)).one()
    if changed:
        view = member_view(conn, row)  # to everyone: never the instruction
        view["changed"] = changed
        emit(
            conn,
            mine.project.id,
            "member_updated",
            ["all"],
            view,
            actor=Actor(mine.id, via=caller.via),
            subject=("member", member_id),
        )
    return _patched(conn, caller, slug, row.id)


def _policy_humans_only(
    conn: Connection, mine: Membership, caller: Caller, target: Any, change: Any
) -> None:
    """Before anything else (§2.3): an agent never decides what happens to a human's
    work, nor that a human takes over work."""
    if caller.kind == "human":
        return
    if target.agent_id is None:
        raise humans_only("a human's availability_policy is set by humans only")
    for entry in (change.substitutes or []) if change is not None else []:
        if entry.startswith("hum-") and _is_member(conn, mine.project.id, entry):
            raise humans_only("only a human names a human as a substitute")


def _is_member(conn: Connection, project_id: str, member_id: str) -> bool:
    try:
        member_row(conn, project_id, member_id)
    except ApiError:
        return False
    return True


def _availability_policy(
    conn: Connection, mine: Membership, target: Any, change: Any
) -> dict[str, Any]:
    """The policy as it will be stored: the fields named over the current ones, `invalid`
    naming every bad field (§6.12)."""
    if change is None:
        return dict(availability.DEFAULT_POLICY)
    policy = availability.policy_of(target)
    for name in ("on_unavailable", "grace_minutes"):
        if getattr(change, name) is not None:
            policy[name] = getattr(change, name)
    if change.substitutes is not None:
        policy["substitutes"] = list(dict.fromkeys(change.substitutes))
    errors = availability.policy_errors(conn, mine.project.id, target, policy)
    if errors:
        raise invalid(errors)
    return policy


def set_paused(
    conn: Connection,
    change: Change,
    target: Any,
    reason: str | None,
    *,
    instance: str | None = None,
) -> None:
    """Set or clear `paused` (§5.3), naming `change.by`: the membership's, or with
    `instance` that agent instance's alone. Setting it tells the member itself (its
    long-poll wakes; for an instance only that instance), `reports_to` and the admins;
    lifting a pause someone else set tells them the same way, with `paused: null`."""
    now = clock.now()
    values = {
        "paused_reason": reason,
        "paused_since": now if reason else None,
        "paused_by": change.by if reason else None,
        "paused_line": bool(reason) and change.line,
    }
    if instance is None:
        lifts_a_human_pause = reason is None and human_paused(target)
        conn.execute(update(t.membership).where(t.membership.c.id == target.id).values(**values))
    else:
        held = instances.require_active(conn, target, instance, "instance")
        lifts_a_human_pause = reason is None and instances.human_paused(target, held)
        conn.execute(
            update(t.instance_attachment)
            .where(instances.attachment_of(held.id, target.id))
            .values(**values)
        )
    availability.reconcile_ids(conn, [target.id], change.actor)
    if reason is None and not lifts_a_human_pause:
        return
    row = conn.execute(select(t.membership).where(t.membership.c.id == target.id)).one()
    view = member_view(conn, row)
    payload = {"session": view.get("session"), "paused": view["paused"]}
    audience = [f"member:{view['id']}", "trust:admin"]
    if instance is not None:
        shown = next(i for i in view["instances"] if i["id"] == instance)
        payload = {"session": shown["session"], "paused": shown["paused"], "instance": instance}
        audience[0] = instances.token(view["id"], instance)
    if view["reports_to"]:
        audience.insert(1, f"member:{view['reports_to']}")
    emit(
        conn,
        change.project.id,
        "session_paused",
        audience,
        payload,
        actor=change.actor,
        subject=("member", view["id"]),
    )


def _leaving_tokens(conn: Connection, project_id: str) -> list[str]:
    """`member:<id>` of every active human with trust `owner` or `admin` (§6.2).

    A `member_updated` from the member leaving is addressed to them as well as
    broadcast. A removal's own event is not: this is only the leaving."""
    humans = conn.execute(
        select(t.membership.c.human_id)
        .where(
            t.membership.c.project_id == project_id,
            t.membership.c.human_id.is_not(None),
            t.membership.c.trust.in_(("owner", "admin")),
            t.membership.c.active.is_(True),
        )
        .order_by(t.membership.c.joined_at, t.membership.c.id)
    ).scalars()
    return [f"member:{human_id}" for human_id in humans]


def apply_remove(conn: Connection, change: Change, target: Any) -> None:
    """Remove a membership (§6.2): its credentials revoked on the approver's authority,
    its claims released, every `reports_to` that names it cleared. A human leaving is
    this same path; only the `member_updated` audience differs."""
    from maity_hub import onboarding
    from maity_hub.routes.requests import return_held_by, withdraw_owners_round

    onboarding.member_removed(
        conn, change.project.id, target.agent_id or target.human_id, change.actor
    )
    foreign_agent.withdraw_open(conn, target.id, change.actor, "member_removed")
    cross_owner.withdraw_for_member(conn, target.id, change.actor)  # §6.2 "Pending"
    from maity_hub import briefing_firewall

    briefing_firewall.release(conn, target.id, change.actor)  # its holds and notices (§6.28)
    withdraw_owners_round(conn, target.id, change.actor)  # §20.7
    return_held_by(conn, target.id, change.by)  # §7
    bridges.end_for_member(conn, target.id, change.actor, "member_removed")  # §2.3
    from maity_hub import claim_requests

    # Its waiting claim requests, before its instances are revoked (§6.5, `gone`).
    claim_requests.member_left(conn, target.id, "gone", change.actor)
    now = clock.now()
    credentials = (
        conn.execute(
            select(t.credential.c.id)
            .select_from(instances.credential_join())
            .where(t.instance_attachment.c.membership_id == target.id, instances.attached_now())
        )
        .scalars()
        .all()
    )
    for credential_id in credentials:
        revoke(
            conn,
            credential_id,
            "member_removed",
            by=change.approver,
            holder_moves=True,
            member_goes=True,
        )
    placements.membership_removed(conn, target.id, change.actor, change.approver)
    takeovers.membership_removed(conn, target.id, change.actor)
    released = isolation.release_claims(conn, target.id)
    conn.execute(
        update(t.membership)
        .where(t.membership.c.id == target.id)
        .values(active=None, removed_at=now, changed_via=change.via)
    )
    removed = conn.execute(select(t.membership).where(t.membership.c.id == target.id)).one()
    cards.drop_signatures(
        conn, change.project.id, removed.agent_id or removed.human_id, change.actor
    )
    view = member_view(conn, removed)  # to everyone: never the briefing
    # Leaving: the actor is the member. A removal's actor is someone else, and that
    # event stays broadcast-only apart from the tokens every `member_updated` gains.
    audience = ["all"]
    if removed.human_id is not None and change.actor.membership_id == removed.id:
        audience += _leaving_tokens(conn, change.project.id)
    emit(
        conn,
        change.project.id,
        "member_updated",
        audience,
        view,
        actor=change.actor,
        subject=("member", view["id"]),
    )
    isolation.tell_released(conn, released, change.actor, change.project)
    # The chain never names a former member: nor does a join still to be used.
    reported = conn.execute(
        select(t.membership.c.id).where(
            t.membership.c.reports_to == target.id, t.membership.c.active.is_(True)
        )
    ).scalars()
    for report_id in sorted(reported):
        before = conn.execute(select(t.membership).where(t.membership.c.id == report_id)).one()
        conn.execute(
            update(t.membership)
            .where(t.membership.c.id == report_id)
            .values(
                reports_to=None,
                line_consent=False,  # the edge ended (§6.2)
                changed_by_credential=change.credential_id,
                changed_via=change.via,
            )
        )
        row = conn.execute(select(t.membership).where(t.membership.c.id == report_id)).one()
        report = member_view(conn, row)
        emit(
            conn,
            change.project.id,
            "member_updated",
            ["all"],
            {**report, "changed": ["reports_to"]},
            actor=change.actor,
            subject=("member", report["id"]),
        )
        line.edge_ended(conn, change, before)
    conn.execute(
        update(t.join_link)
        .where(t.join_link.c.reports_to == target.id, t.join_link.c.used_at.is_(None))
        .values(reports_to=None)
    )
    if removed.agent_id is not None:
        # Nor does a join still open bring the agent back (§3.3, §6.2): every unused join
        # naming it is revoked, whatever it adds. A runner's pickups went with their
        # placements above, as the hub's own revocation (`placements.revoke_unused_joins`).
        j = t.join_link.c
        join_revocation.revoke(
            conn,
            j.project_id == change.project.id,
            j.agent_id == removed.agent_id,
            j.placement_id.is_(None),
            j.used_at.is_(None),
            j.burned_at.is_(None),
            j.expires_at > now,
            by=None if change.actor == agent_owners.HUB else change.approver,
            actor_in=lambda _project_id: change.actor,
        )
    placements.forget_boss(conn, change.project.id, target.id)
    # Out of every group chat too, which may close one (§6.2, §9.2).
    group_chats.membership_removed(conn, target, change.actor, change.by)
    if removed.agent_id is not None:
        from maity_hub import cross_chats

        cross_chats.membership_ended(conn, removed.agent_id, change.by)
    pins.prune(conn, change.project.id)  # its direct chats go with it (§9.1, §9.3)
    attachments.drop_pending(conn, target.id)  # its pending uploads go (§6.2)
    seats.reset(conn, change.project.id, removed, change.actor)
    instances.refresh_team_wake(conn, change.project.id)  # it may have been the last team
    if removed.human_id is not None:  # its joins and placements go, and its agents may (§6.2)
        agent_owners.human_left(conn, change.project, removed.human_id, change.actor, change.by)


def _leaving(mine: Membership, target: Any) -> bool:
    """A human naming their own member id ends that membership (§6.2, "Leaving a project").

    Any trust, a guest included. An agent naming its own id is not this: it stays on
    `members:admin`, and an admin agent on the consent path."""
    return bool(
        mine.kind == "human"
        and target.human_id is not None
        and target.human_id == mine.principal_id
        and target.removed_at is None
    )


@router.delete("/projects/{owner}/{slug}/members/{member_id}")
def remove_member(slug: str, member_id: str, request: Request, caller: AnyCaller) -> JSONResponse:
    def action(conn: Connection) -> idempotency.Outcome:
        try:
            mine = membership(conn, caller, slug)
        except ApiError as missing:
            # The owner of an agent with trust `outside`, no member, removes it (§6.2, "An
            # outsider removes their own agent").
            owner, target = _outside_agent_of(conn, caller, slug, member_id, missing, removed=True)
            return _owner_removes(conn, caller, owner.project, target, None)
        agent_admin = mine.kind == "agent" and in_admin_team(mine.trust, mine.role)
        target = member_row_or_removed(conn, mine.project.id, member_id)
        leaving = _leaving(mine, target)
        if mine.kind == "agent" and target.agent_id is None:  # whatever the agent's role
            raise humans_only("an agent never removes a human's membership")
        if (
            not leaving
            and not agent_admin
            and not mine.may("members:admin")
            and mine.kind == "human"
            and _owns_outside(conn, caller, target)
        ):
            # A member who owns an agent with trust `outside` removes it too (§6.2).
            return _owner_removes(conn, caller, mine.project, target, mine.id)
        # Leaving needs no `members:admin` and is not `owner_only` (that is removing
        # another owner). The last owner and the namespace owner still cannot.
        if not leaving and not agent_admin:
            mine.require("members:admin")
        if agent_admin:  # before the idempotent answer: it carries the briefing
            admin_agents.check_target(mine, target)
        if target.active is None:  # removed already: DELETE is idempotent (§6.2)
            return idempotency.Outcome(
                200, "member", str(target.id), load_member(conn, str(target.id))
            )
        if agent_admin:
            # An admin agent never removes on the call: the owner gives the go (§2.3 ᵃ).
            request_id = admin_agents.propose(conn, mine, caller, target, {"action": "remove"})
            return idempotency.Outcome(202, "request", request_id, _request(conn, request_id))
        if not leaving and target.trust == "owner" and mine.trust != "owner":
            raise owner_only("only an owner removes an owner")
        if target.trust == "owner" and _owners(conn, mine.project.id) <= 1:
            raise invalid({"member": "last_owner"}, "the last owner cannot be removed")
        if target.human_id is not None:  # the namespace owner stays a member (§6.25)
            namespace.namespace_owner_of(conn, target.human_id, [mine.project.id])
        apply_remove(conn, change_of(mine, caller), target)
        # The answer goes to the caller, like a repeated DELETE's.
        return idempotency.Outcome(200, "member", str(target.id), load_member(conn, str(target.id)))

    return idempotency.run(engine_of(request), request, caller, action)


def _owner_removes(
    conn: Connection, caller: Caller, project: Any, target: Any, membership_id: int | None
) -> idempotency.Outcome:
    """The human who owns an agent with trust `outside` removes it from the project, member or
    not, without `members:admin` and without consent (§6.2, "An outsider removes their own
    agent"; the maintainer's ruling of 2026-11-29, tsk-s80r0zyp5ya3): the removal's cascade
    unchanged, the owner the `actor`, a repeat answered `200` as it is. Not while the agent
    is isolated: an isolated membership stays and counts until a human with `members:admin`
    removes it or lifts the isolation (§6.2, "Isolation"; review A2885)."""
    if target.active is not None:
        if target.isolated_since is not None:
            raise ApiError(
                403,
                "forbidden",
                "the agent is isolated in this project: only its admins remove it now",
                {"reason": "isolated"},
            )
        change = Change(
            project,
            line.owner_actor(caller, membership_id),
            caller.principal_id,
            caller.principal_id,
            caller.credential_id,
            caller.via,
        )
        apply_remove(conn, change, target)
    return idempotency.Outcome(200, "member", str(target.id), load_member(conn, str(target.id)))


class IsolateIn(Strict):
    # Trimmed first: a reason of blanks is none (§6.2, 1–500 characters).
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


def _isolation_target(conn: Connection, mine: Membership, caller: Caller, member_id: str) -> Any:
    """Only a human with `members:admin` isolates, and only an agent member (§6.2)."""
    if mine.kind == "agent":
        raise humans_only("only a human isolates an agent")
    mine.require("members:admin")
    target = member_row(conn, mine.project.id, member_id)
    if target.agent_id is None:
        raise invalid({"member": "not_an_agent"}, "a human member cannot be isolated")
    return target


@router.post("/projects/{owner}/{slug}/members/{member_id}/isolate")
def isolate_member(
    slug: str, member_id: str, body: IsolateIn, request: Request, caller: AnyCaller
) -> JSONResponse:
    """Stop an agent at once, whoever brought it (§6.2, "Isolation")."""

    def action(conn: Connection) -> idempotency.Outcome:
        mine = membership(conn, caller, slug)
        target = _isolation_target(conn, mine, caller, member_id)
        isolation.isolate(
            conn, mine.project, target, body.reason, mine.principal_id, caller.actor(mine.id)
        )
        return idempotency.Outcome(200, "member", str(target.id), load_member(conn, str(target.id)))

    return idempotency.run(engine_of(request), request, caller, action)


class LiftIn(Strict):
    # The events of the isolation stay out of what the agent may read for good (§6.2).
    hide_isolation_events: bool = False


@router.delete("/projects/{owner}/{slug}/members/{member_id}/isolate")
def lift_isolation(
    slug: str,
    member_id: str,
    request: Request,
    caller: AnyCaller,
    body: LiftIn | None = None,
) -> JSONResponse:
    """Give an isolated agent its access back, nothing it held (§6.2, "Isolation")."""

    def action(conn: Connection) -> idempotency.Outcome:
        mine = membership(conn, caller, slug)
        target = _isolation_target(conn, mine, caller, member_id)
        agent_owners.refuse_lift(conn, mine.project, target)  # an owner who is no member (§6.2)
        isolation.lift(
            conn,
            mine.project,
            target,
            mine.principal_id,
            caller.actor(mine.id),
            hide=bool(body and body.hide_isolation_events),
        )
        return idempotency.Outcome(200, "member", str(target.id), load_member(conn, str(target.id)))

    return idempotency.run(engine_of(request), request, caller, action)


def _may_manage_credentials(conn: Connection, mine: Membership, target: Any) -> None:
    if not _manages_credentials(conn, mine, target):
        raise forbidden("credentials:admin")


def _manages_credentials(conn: Connection, mine: Membership, target: Any) -> bool:
    """`credentials:admin`, or the human who owns the agent (§10)."""
    if mine.may("credentials:admin"):
        return True
    if mine.kind == "human" and target.agent_id is not None:
        owner = conn.execute(
            select(t.agent_profile.c.owner_id).where(t.agent_profile.c.id == target.agent_id)
        ).scalar()
        return bool(owner == mine.principal_id)
    return False


@router.get("/projects/{owner}/{slug}/members/{member_id}/credentials")
def list_credentials(
    slug: str, member_id: str, request: Request, caller: AnyCaller
) -> JSONResponse:
    with engine_of(request).begin() as conn:
        try:
            mine: Any = membership(conn, caller, slug)
        except ApiError as missing:
            # The owner of an agent with trust `outside` lists its credentials (§2.3, §10).
            mine, target = _outside_agent_of(conn, caller, slug, member_id, missing, removed=True)
        if isinstance(mine, access.OutsideOwner):
            pass  # `target` is its own agent, read above
        elif access.reads_from_outside(mine):
            if mine.bridged or member_id != mine.principal_id:
                raise not_found()
            target = mine.row
        else:
            target = member_row_or_removed(conn, mine.project.id, member_id)
            _may_manage_credentials(conn, mine, target)
        since = clock.now() - REVOKED_LISTED
        a = t.instance_attachment
        rows = conn.execute(
            instances.credential_rows().where(
                a.c.membership_id == target.id,
                t.credential.c.revoked_at.is_(None) | (t.credential.c.revoked_at > since),
                # A detached attachment on purpose, for 30 days like a revoked credential:
                # §10 lists a credential detached from this project for that long (§6.17).
                a.c.detached_at.is_(None) | (a.c.detached_at > since),
            )
        ).all()
        rows = sorted(
            rows,
            key=lambda r: (r.revoked_at is not None or r.detached_at is not None, r.created_at),
        )
        return JSONResponse(
            {"items": [credential_view(conn, r) for r in rows], "next_cursor": None}
        )


@router.post("/projects/{owner}/{slug}/credentials/{credential_id}/revoke")
def revoke_credential(
    slug: str, credential_id: str, body: RevokeIn, request: Request, caller: AnyCaller
) -> JSONResponse:
    def action(conn: Connection) -> idempotency.Outcome:
        try:
            mine: Any = membership(conn, caller, slug)
        except ApiError as missing:
            mine = _credential_owner_outside(conn, caller, slug, credential_id, missing)
        row = conn.execute(
            instances.credential_rows()
            .add_columns(t.membership.c.project_id)
            .join(t.membership, t.membership.c.id == t.instance_attachment.c.membership_id)
            .where(
                t.credential.c.id == credential_id,
                t.membership.c.project_id == mine.project.id,
                # A project the instance was detached from revokes nothing (§6.17).
                t.instance_attachment.c.detached_at.is_(None),
            )
        ).first()
        if row is None or row.project_id != mine.project.id:
            raise not_found()
        if access.reads_from_outside(mine) and (mine.bridged or row.membership_id != mine.id):
            # Only its own credentials, as it lists them (§2.3 "What it writes", §10): any
            # other is `not_found`, as one that does not exist.
            raise not_found()
        target = conn.execute(
            select(t.membership).where(t.membership.c.id == row.membership_id)
        ).one()
        _may_manage_credentials(conn, mine, target)
        if row.revoked_at is None:
            reason = body.reason or "revoked"
            revoke(conn, credential_id, reason, by=caller.principal_id)
            emit(
                conn,
                mine.project.id,
                "credential_revoked",
                [f"member:{row.agent_id}", "trust:owner"],
                {"credential_id": credential_id, "reason": reason},
                actor=line.owner_actor(caller, None if mine.id == -1 else mine.id),
                subject=("credential", credential_id),
            )
        key = credential_key(credential_id, row.membership_id)
        return idempotency.Outcome(200, "credential", key, load_credential(conn, key))

    return idempotency.run(engine_of(request), request, caller, action)


def _credential_owner_outside(
    conn: Connection, caller: Caller, slug: str, credential_id: str, missing: ApiError
) -> access.OutsideOwner:
    """Once the caller's membership was not found: the caller as an `access.OutsideOwner`
    when the credential is attached in the project to an agent with trust `outside` they own
    (§2.3, §10; tsk-s80r0zyp5ya3); otherwise `missing` again, as before."""
    if missing.code != "not_found":
        raise missing
    project = namespace.resolve(conn, slug)
    if project is None:
        raise missing
    member_id = conn.execute(
        select(t.membership.c.agent_id)
        .join(t.instance_attachment, t.instance_attachment.c.membership_id == t.membership.c.id)
        .where(
            t.instance_attachment.c.credential_id == credential_id,
            t.membership.c.project_id == project.id,
        )
    ).scalar()
    if member_id is None:
        raise missing
    owner, _ = _outside_agent_of(conn, caller, slug, str(member_id), missing, removed=True)
    return owner
