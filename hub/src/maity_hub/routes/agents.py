"""Agent profiles: a human's agents, across projects (docs/api.md §6.3)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import StrictBool, StrictStr
from sqlalchemy import Connection, and_, insert, or_, select, update

from maity_hub import (
    agent_owners,
    allowed_projects,
    attached,
    avatars,
    chat_access,
    clock,
    events,
    forge_identity,
    handles,
    idempotency,
    join_revocation,
    limits,
    moderation,
    namespace,
    placements,
    principal_locks,
    public_note,
    public_people,
    public_projects,
    write_guard,
)
from maity_hub import tables as t
from maity_hub.access import owns_agent
from maity_hub.auth.caller import Caller
from maity_hub.deps import AnyCaller, HumanCaller, engine_of, settings_of
from maity_hub.errors import (
    ApiError,
    agents_only,
    forbidden,
    humans_only,
    invalid,
    not_found,
    rate_limited,
    unauthenticated,
)
from maity_hub.events import Actor
from maity_hub.ids import new_id
from maity_hub.member_views import agent_view
from maity_hub.models import HANDLE_PATTERN, GitIdentity, Name, Strict, title
from maity_hub.plain_text import plain_name
from maity_hub.ratelimit import Limiter
from maity_hub.scopes import OUTSIDE

router = APIRouter()

# The profiles one human deletes in a day (§6.3): deleting one is rare.
PROFILE_DELETIONS_DAY = Limiter(10, 86400, name="routes.agents.PROFILE_DELETIONS_DAY")
# What `project_texts` takes (§6.3): a change applies at once with a notice, or waits for a go.
PROJECT_TEXTS = ("consent_at_join", "consent_per_change")
# What `agent_chat_outgoing` takes (§6.3): a post in an agent chat leaves at once, or waits
# for the owner to send it or hand it back.
AGENT_CHAT_OUTGOING = ("direct", "review")


class AgentCreate(Strict):
    handle: str = title(pattern=HANDLE_PATTERN)
    display_name: Name = title()
    git_identity: GitIdentity | None = None


class AgentPatch(Strict):
    handle: str | None = None  # checked by handles.rename: format, taken, aliases (§6.24)
    display_name: Name | None = title(default=None)
    git_identity: GitIdentity | None = None
    # null: any project; a list of full names limits where the agent may go (§6.3)
    allowed_projects: Any = None
    avatar_motif: Any = None  # a motif's name or null (§6.10), checked against the set
    # How another owner's project's briefing changes reach it (§6.3, §6.28).
    project_texts: Any = None
    # Whether a post in an agent chat leaves at once or after the owner's look (§6.3, §9.8).
    agent_chat_outgoing: Any = None
    # The public note (§6.3): whether its page shows it, whether each change waits for the
    # owner's go, and `null` to clear it.
    public_note_visible: StrictBool | None = None
    public_note_changes: Any = None
    public_note: Any = None


class PublicNoteIn(Strict):
    text: StrictStr | None = None  # absent or null: `required` (`public_note.text_problem`)


async def owner_caller(caller: AnyCaller) -> Caller:
    """A profile's owner, as a human: an agent's call is `humans_only` (§6.3), whatever field
    it names; any other caller is refused as `HumanCaller` refuses it."""
    if caller.kind == "agent":
        raise humans_only("only the owner of an agent profile changes it, as a human")
    if caller.kind != "human":
        raise forbidden(message="this endpoint is for humans")
    return caller


OwnerCaller = Annotated[Caller, Depends(owner_caller)]


async def note_writer(caller: AnyCaller) -> Caller:
    """The agent itself (§6.3): a human's call is `agents_only`, as the note is the agent's to
    write; any other caller is refused as `AgentCaller` refuses it."""
    if caller.kind == "human":
        raise agents_only("an agent writes its own public note; its owner hides or clears it")
    if caller.kind != "agent":
        raise forbidden(message="this endpoint is for agent credentials")
    return caller


NoteWriter = Annotated[Caller, Depends(note_writer)]


def load_agent(conn: Connection, agent_id: str) -> dict[str, Any]:
    return agent_view(conn, _row(conn, agent_id))


idempotency.register(
    "agent",
    idempotency.plain(load_agent),
    # the owner's profile (§6.3)
    lambda conn, agent_id, caller: owns_agent(conn, caller, agent_id),
)


def _row(conn: Connection, agent_id: str) -> Any:
    return conn.execute(select(t.agent_profile).where(t.agent_profile.c.id == agent_id)).one()


def owned(
    conn: Connection, agent_id: str, owner_id: str, *, deleted: bool = False, lock: bool = False
) -> Any:
    """The caller's own profile; a deleted one only where `deleted` says so (§6.3)."""
    query = select(t.agent_profile).where(
        t.agent_profile.c.id == agent_id, t.agent_profile.c.owner_id == owner_id
    )
    row = conn.execute(query.with_for_update() if lock else query).first()
    if row is None or (row.deleted_at is not None and not deleted):
        raise not_found()
    return row


def create_profile(
    conn: Connection,
    owner_id: str,
    handle: str,
    display_name: str,
    git: GitIdentity | None,
    limit: int | None = None,
    *,
    placement: bool = False,
) -> str:
    """A new profile of `owner_id`; `agent_limit` at `limit` profiles that are not deleted
    (§16.5, None for no limit). The owner's row is locked for the count, so two creations
    at `limit − 1` give one profile and one `agent_limit`, whichever endpoint they came by.
    `placement` is the exchange of a placement's pickup code, a link already issued: §16.5
    gates only `POST /agents` and a join that names a new handle, so it skips the whole
    gate, an override on the owner's account included, and is never counted.
    `invalid` when the handle is the handle or an alias of another of their profiles (a
    deleted profile's are free, §6.3), or an active placement will create one with it
    (§6.24) unless `placement`: this is that placement's pickup. A display name with a
    character the plain-text rule refuses is `control_character` here too, whichever body
    carried it (§1.7.1)."""
    if not plain_name(display_name):
        raise invalid({"display_name": "control_character"})
    if not placement:
        limits.refuse_over(conn, limits.AGENTS, owner_id, limit)
    handles.ensure_free(conn, owner_id, handle, exclude="placement" if placement else None)
    agent_id = new_id("agent")
    conn.execute(
        insert(t.agent_profile).values(
            id=agent_id,
            owner_id=owner_id,
            handle=handle,
            display_name=display_name,
            git_name=git.name if git else None,
            git_email=git.email if git else None,
            created_at=clock.now(),
        )
    )
    avatars.store_generated(conn, agent_id)  # an agent always has a picture (§6.10)
    return agent_id


@router.get("/agents")
def list_agents(
    request: Request, caller: HumanCaller, allowed_in: str | None = None
) -> JSONResponse:
    if allowed_in is not None and namespace.FULL_NAME.fullmatch(allowed_in) is None:
        raise invalid({"allowed_in": "format"}, "allowed_in is a project's <owner>/<slug>")
    with engine_of(request).begin() as conn:
        rows = conn.execute(
            select(t.agent_profile)
            .where(
                t.agent_profile.c.owner_id == caller.human_id,
                t.agent_profile.c.deleted_at.is_(None),
            )
            .order_by(t.agent_profile.c.handle)
        ).all()
        if allowed_in is not None:  # only the profiles the project is allowed for (§6.3)
            admitted = allowed_projects.admits_names(
                conn, [r.allowed_projects for r in rows], allowed_in
            )
            rows = [r for r, admits in zip(rows, admitted, strict=True) if admits]
        pictures = avatars.states(conn, [r.id for r in rows])  # one query for the list
        items = [agent_view(conn, r, pictures[r.id]) for r in rows]
        return JSONResponse({"items": items, "next_cursor": None})


@router.post("/agents")
def create_agent(body: AgentCreate, request: Request, caller: HumanCaller) -> JSONResponse:
    def action(conn: Connection) -> idempotency.Outcome:
        limit = limits.of(conn, settings_of(request), "max_agents_per_human")
        agent_id = create_profile(
            conn, caller.principal_id, body.handle, body.display_name, body.git_identity, limit
        )
        return idempotency.Outcome(201, "agent", agent_id, load_agent(conn, agent_id))

    return idempotency.run(engine_of(request), request, caller, action)


@router.get("/agents/{agent_id}")
def get_agent(agent_id: str, request: Request, caller: HumanCaller) -> JSONResponse:
    with engine_of(request).begin() as conn:
        return JSONResponse(
            agent_view(conn, owned(conn, agent_id, caller.principal_id, deleted=True))
        )


@router.patch("/agents/{agent_id}")
def patch_agent(
    agent_id: str, body: AgentPatch, request: Request, caller: OwnerCaller
) -> JSONResponse:
    given = body.model_fields_set
    if "public_note_visible" in given and body.public_note_visible is None:
        raise invalid({"public_note_visible": "required"})
    if (
        "public_note_changes" in given
        and body.public_note_changes not in public_note.CHANGES_VALUES
    ):
        raise invalid({"public_note_changes": "unknown"})
    # The owner clears the note and never edits it: the note is the agent's own voice (§6.3,
    # "The public note"; the maintainer's decision of 2026-12-23, req-2rjx4nt67c39).
    if "public_note" in given and body.public_note is not None:
        raise invalid({"public_note": "agent_writes"}, "the agent writes its note; null clears it")

    def action(conn: Connection) -> idempotency.Outcome:
        # The lock first: a reset holds this row until its hold is written, so a display
        # name reads that hold. `handles.rename` locks the same row, then the handle lock.
        owned(conn, agent_id, caller.principal_id, lock=True)
        if "handle" in given:
            if body.handle is None:  # as in `PATCH /me`: null renames nothing
                raise invalid({"handle": "required"})
            alias_limit = limits.bounded(conn, settings_of(request), limits.ALIASES)
            done = handles.rename(
                conn, agent_id, caller.principal_id, body.handle, alias_limit=alias_limit
            )
            if done is not None:
                handles.announce(conn, caller, agent_id, caller.principal_id, *done)
        values: dict[str, Any] = {}
        if "display_name" in given and body.display_name is not None:
            # A name moderation reset stays so while its hold stands (§16.8).
            moderation.refuse_held(conn, "profile", agent_id, "remove")
            values["display_name"] = body.display_name
        if "git_identity" in given:
            git = body.git_identity
            values.update(git_name=git.name if git else None, git_email=git.email if git else None)
        if "allowed_projects" in given:  # the owner's, as a human (§6.3)
            values["allowed_projects"] = allowed_projects.parse(body.allowed_projects)
        if "project_texts" in given:  # the owner's, as a human (§6.3)
            if body.project_texts not in PROJECT_TEXTS:
                raise invalid({"project_texts": "unknown"})
            values["project_texts"] = body.project_texts
        if "agent_chat_outgoing" in given:  # the owner's, as a human (§6.3)
            # Read at each post of the agent (§9.8): no message already posted moves with it.
            if body.agent_chat_outgoing not in AGENT_CHAT_OUTGOING:
                raise invalid({"agent_chat_outgoing": "unknown"})
            values["agent_chat_outgoing"] = body.agent_chat_outgoing
        if values:
            conn.execute(
                update(t.agent_profile).where(t.agent_profile.c.id == agent_id).values(**values)
            )
        if "display_name" in values:  # a text shown on public pages is replaced at once (§16.9)
            public_projects.touch_of_agent(conn, agent_id)
            public_people.touch_owner_of(conn, agent_id)  # its owner's page lists it
        if "avatar_motif" in given:  # the owner's change: the event names no actor (§6.10)
            avatars.choose_motif(conn, agent_id, body.avatar_motif, caller)
        # The note's switches and its clearing, the owner's: no event, as `public_bio` (§6.3).
        if body.public_note_visible is not None:
            public_note.set_visible(conn, agent_id, body.public_note_visible)
        if "public_note_changes" in given:
            public_note.set_changes(conn, agent_id, body.public_note_changes)
        if "public_note" in given:  # null, checked above; a request that waits is withdrawn
            public_note.owner_clear(conn, agent_id)
        return idempotency.Outcome(200, "agent", agent_id, load_agent(conn, agent_id))

    return idempotency.run(engine_of(request), request, caller, action)


# --- the agent's own public note (§6.3, "The public note") ------------------------------------


def _load_note(conn: Connection, agent_id: str) -> dict[str, Any]:
    return public_note.view(conn, agent_id)


idempotency.register(
    "public_note",
    idempotency.plain(_load_note),
    # the agent's own note: no other caller replays its write
    lambda conn, agent_id, caller: caller.kind == "agent" and str(caller.agent_id) == agent_id,
)


def _note_writer_locked(conn: Connection, caller: Caller) -> tuple[list[Any], bool]:
    """The caller's attachments for a write of its note, read under the locks that guard it.
    The owner's account lock first, shared, as every change of an account without its
    session takes it (`write_guard.share`): the deletion of the owner's account takes it
    exclusively before its projects and the profiles (`account_deletion.confirm`), so the two
    run one after the other and never each hold what the other waits for. Then the profile
    row, then in one pass in the order of their ids the attachments' projects and those of
    the note's open requests (`public_note.request_projects`), which the write withdraws or
    updates: the order of `DELETE /agents/{id}`, and no project is locked after another of a
    higher id or after the owner's human row. A moderation reset holds the row until its hold
    is written; an isolation, a detach or a revocation takes the project lock, so one that
    landed after the first read is seen by `attached.every_locked`; a deletion of the profile
    holds the row to its commit, and the tombstone read under it refuses as its revoked
    credential would (`unauthenticated`). Nothing is written past any of them."""
    agent_id = str(caller.agent_id)
    owner = conn.execute(
        select(t.agent_profile.c.owner_id).where(t.agent_profile.c.id == agent_id)
    ).scalar()
    if owner is not None:
        write_guard.share(conn, str(owner))
    principal_locks.lock_principal(conn, agent_id)
    requests = public_note.request_projects(conn, agent_id)
    targets, single = attached.every_locked(conn, caller, None, also=requests)
    profile = conn.execute(
        select(t.agent_profile.c.deleted_at).where(t.agent_profile.c.id == agent_id)
    ).first()
    if profile is None or profile.deleted_at is not None:
        raise unauthenticated()
    return targets, single


@router.get("/me/public-note")
def my_public_note(request: Request, caller: NoteWriter) -> JSONResponse:
    with engine_of(request).begin() as conn:
        return JSONResponse(public_note.view(conn, str(caller.agent_id)))


@router.put("/me/public-note")
def put_my_public_note(body: PublicNoteIn, request: Request, caller: NoteWriter) -> JSONResponse:
    """The agent writes its note from any instance and any membership, a guest's included;
    refused `isolated` only while every attachment is, as `PUT /me/soul`
    (`auth.caller.refuse_isolated_everywhere`). `by.project` names the project for an
    instance with one attachment, null for one in several. Under `autonomous` it is live at
    once (`200`) and the owner's notice is filed or updated; under `confirm` it waits for the
    owner's go (`202`, `pending` set), its request filed in the project of the first
    attachment that is not isolated (§6.3)."""
    text = public_note.check_text(body.text)

    def action(conn: Connection) -> idempotency.Outcome:
        agent_id = str(caller.agent_id)
        targets, single = _note_writer_locked(conn, caller)
        moderation.refuse_held(conn, "profile", agent_id, "remove")  # a removed note stays so
        public_note.count_change(conn, agent_id)
        by = public_note.Author(
            "agent",
            agent_id,
            instance=caller.instance,
            project_id=str(targets[0].project_id) if single else None,
            session_id=caller.session_id,
        )
        where = public_note.FiledIn(str(targets[0].project_id), targets[0].membership_id)
        if public_note.changes(conn, agent_id) == "confirm":
            public_note.propose(conn, agent_id, text, by, where)
        else:
            public_note.agent_write(conn, agent_id, text, by, where)
        view = public_note.view(conn, agent_id)
        # `202` while a text waits for the owner's go; a text equal to the live one under
        # `confirm` with nothing waiting changes nothing and answers as it is.
        status = 202 if view["pending"] is not None else 200
        return idempotency.Outcome(status, "public_note", agent_id, view)

    return idempotency.run(engine_of(request), request, caller, action)


@router.delete("/me/public-note")
def delete_my_public_note(request: Request, caller: NoteWriter) -> JSONResponse:
    """The agent clears its note, at once: taking something off a page never waits (§16.9).
    A text that waits goes with it and its request is withdrawn (`superseded`); under
    `autonomous` the owner's notice says so (§6.3). Allowed under a moderation hold, which
    keeps a removed note off anyway."""

    def action(conn: Connection) -> idempotency.Outcome:
        agent_id = str(caller.agent_id)
        targets, _ = _note_writer_locked(conn, caller)
        public_note.count_change(conn, agent_id)
        where = public_note.FiledIn(str(targets[0].project_id), targets[0].membership_id)
        public_note.agent_clear(conn, agent_id, where)
        return idempotency.Outcome(200, "public_note", agent_id, public_note.view(conn, agent_id))

    return idempotency.run(engine_of(request), request, caller, action)


class ProfileInUse(ApiError):
    def __init__(
        self,
        memberships: list[dict[str, Any]],
        placements: list[str],
        message: str = "the profile is a member or runs; delete it with cascade=true",
    ) -> None:
        super().__init__(
            409,
            "profile_in_use",
            message,
            {"memberships": memberships, "placements": placements},
        )


def _in_use(conn: Connection, agent_id: str) -> tuple[list[Any], list[str]]:
    """The profile's active memberships, and the active placements that run them or that
    admit the profile where it is no member yet (§6.3, §15.6): either makes it in use."""
    members = conn.execute(
        namespace.join_owner(
            select(
                t.membership, t.project.c.slug, namespace.owner_handle().label("owner_handle")
            ).join(t.project, t.project.c.id == t.membership.c.project_id)
        )
        .where(t.membership.c.agent_id == agent_id, t.membership.c.active.is_(True))
        .order_by(t.project.c.slug)
    ).all()
    p = t.placement.c
    admitting = and_(p.agent_id == agent_id, p.membership_id.is_(None))
    runs = or_(p.membership_id.in_([m.id for m in members]), admitting) if members else admitting
    running = conn.execute(select(p.id).where(runs, p.active.is_(True)).order_by(p.id)).scalars()
    return list(members), list(running)


def _owner_actor(conn: Connection, caller: Any, project_id: str) -> Actor:
    """The deleting owner as an event's actor (§6.3): their membership in that project,
    or the human without one."""
    own = conn.execute(
        select(t.membership.c.id).where(
            t.membership.c.project_id == project_id,
            t.membership.c.human_id == caller.human_id,
            t.membership.c.active.is_(True),
        )
    ).scalar()
    if own is not None:
        member: Actor = caller.actor(own)
        return member
    outside: Actor = caller.nonmember_actor()
    return outside


@router.delete("/agents/{agent_id}")
def delete_agent(
    agent_id: str, request: Request, caller: HumanCaller, cascade: bool = False
) -> JSONResponse:
    """Delete a profile its owner no longer wants (§6.3): live joins revoked first, the
    profile's memberships removed only with `cascade`, a tombstone kept."""

    def action(conn: Connection) -> idempotency.Outcome:
        row = owned(conn, agent_id, caller.principal_id, deleted=True, lock=True)
        if row.deleted_at is not None:  # a second DELETE answers as it is
            return idempotency.Outcome(200, "agent", agent_id, load_agent(conn, agent_id))
        members, running = _in_use(conn, agent_id)
        if cascade:
            events.lock_projects(conn, (member.project_id for member in members))
            members, running = _in_use(conn, agent_id)
        # An isolated membership with trust `outside` stays until an admin of its project
        # removes it or lifts the isolation (§6.2, §6.3): the cascade does not take it.
        kept = any(m.trust == OUTSIDE and m.isolated_since is not None for m in members)
        if (members or running) and (not cascade or kept):
            entries = [_in_use_entry(agent_id, m) for m in members]
            if kept:
                raise ProfileInUse(
                    entries,
                    running,
                    "an isolated membership stays until an admin of its project removes it "
                    "or lifts the isolation",
                )
            raise ProfileInUse(entries, running)
        wait, mark = PROFILE_DELETIONS_DAY.place(caller.principal_id)
        if wait:
            raise rate_limited(wait)
        events.on_rollback(conn, lambda: PROFILE_DELETIONS_DAY.release(caller.principal_id, mark))
        delete_profile(
            conn,
            agent_id,
            actor_in=lambda project_id: _owner_actor(conn, caller, project_id),
            by=caller.principal_id,
            credential_id=caller.credential_id,
            via=caller.via,
            revoked_by=caller.principal_id,
        )
        handles.retire(conn, agent_id)  # its aliases leave the owner's scope with its handle
        return idempotency.Outcome(200, "agent", agent_id, load_agent(conn, agent_id))

    return idempotency.run(engine_of(request), request, caller, action)


def _in_use_entry(agent_id: str, member: Any) -> dict[str, Any]:
    """One membership of `profile_in_use` (§6.3); `isolated: true` on one with trust
    `outside` that is isolated, which the cascade does not remove."""
    entry: dict[str, Any] = {
        "project": f"{member.owner_handle}/{member.slug}",
        "member_id": agent_id,
        "trust": member.trust,
        "role": member.role,
    }
    if member.trust == OUTSIDE and member.isolated_since is not None:
        entry["isolated"] = True
    return entry


def delete_profile(
    conn: Connection,
    agent_id: str,
    *,
    actor_in: Callable[[str], Actor],
    by: str,
    credential_id: str | None,
    via: str | None,
    revoked_by: str | None = None,
) -> None:
    """Delete a profile as §6.3 does with `cascade`: live joins revoked first, every
    active membership removed (`apply_remove`), the avatar dropped, a tombstone kept.
    `actor_in(project_id)` is the event actor in each project, `by` the human on whose
    authority it happens. The caller has locked the profile row and checked the owner;
    shared by `DELETE /agents/{id}` and the deletion of the owner's account (§2.9).
    `revoked_by` is who the joins' revocation names (§3.1): the owner on `DELETE`, None
    for the account's deletion, which is the hub's own."""
    from maity_hub.routes.members import Change, apply_remove

    now = clock.now()
    members, _ = _in_use(conn, agent_id)
    # No membership is ever created for a deleted profile: its joins go first.
    join_revocation.revoke(
        conn,
        t.join_link.c.agent_id == agent_id,
        t.join_link.c.used_at.is_(None),
        t.join_link.c.burned_at.is_(None),
        t.join_link.c.expires_at > now,
        by=revoked_by,
        actor_in=actor_in,
    )
    # A tombstone keeps no note, no text that waits and no copy of either in a request (§6.3);
    # before the memberships go, so its requests are withdrawn as the profile's deletion and
    # not as a removed proposer's (`placements.membership_removed`).
    public_note.profile_deleted(conn, agent_id)
    for member in members:
        events.lock_project(conn, member.project_id)
        project = conn.execute(select(t.project).where(t.project.c.id == member.project_id)).one()
        change = Change(project, actor_in(project.id), by, by, credential_id, via)
        target = conn.execute(select(t.membership).where(t.membership.c.id == member.id)).one()
        apply_remove(conn, change, target)
    # Placements that would admit it where it is no member yet: no pickup makes one (§6.3).
    placements.profile_deleted(conn, agent_id, actor_in, by)
    avatars.remove_upload(conn, agent_id)  # the generated one applies (§6.10)
    # Its forge write credential assignments go with it (§6.3, §11.8); its memberships are
    # removed above, so no identity is left to change and no record is written for them.
    forge_identity.forget_agent(conn, agent_id)
    conn.execute(
        update(t.agent_profile)
        .where(t.agent_profile.c.id == agent_id)
        .values(deleted_at=now, live=None, avatar_motif=None)
    )
    from maity_hub import cross_chats

    cross_chats.profile_left(conn, agent_id, by, "membership_removed")
    from maity_hub import agent_chats

    agent_chats.profile_deleted(conn, agent_id)  # its open agent chats close (§6.3, §9.8)
    chat_access.forget_agent(conn, agent_id)  # out of every allow and deny entry (§9.6)
    from maity_hub import chat_request

    owner = agent_owners.require_owner(conn, agent_id)
    chat_request.sync(conn, owner)  # out of its owner's open requests, withdrawn when empty
