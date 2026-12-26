"""Project onboarding (§6.1): live defaults and a sticky per-membership check-in."""

from __future__ import annotations

from typing import Any

from pydantic import Field
from sqlalchemy import Connection, func, select, update

from maity_hub import availability, clock, namespace, project_roles
from maity_hub import tables as t
from maity_hub.errors import invalid
from maity_hub.mentions import global_name
from maity_hub.models import Strict
from maity_hub.principals import member_id
from maity_hub.scopes import in_admin_team, token_known, tokens_of


class OnboardingIn(Strict):
    # Taken only to be refused as `moved` (§6.1, §6.28): the project's briefing is its
    # `project` text since the layers, and a setting that named it is refused whole.
    briefing: Any = None
    check_in_with: str | None = Field(default=None, min_length=1, max_length=200)
    # A read/edited/sent-back object is accepted. Only the hub writes these facts.
    version: Any = None
    by: Any = None
    updated_at: Any = None

    def content(self) -> dict[str, Any]:
        return self.model_dump(include={"check_in_with"}, exclude_none=True)


# The setting's `briefing` is no part of it since the briefing moved to the `project` text
# (§6.28): what is stored there is the rollback copy (`briefing_texts.mirrored`, until 0.1.6),
# never shown, so a read sent back is never refused as `moved`.
MOVED = "briefing"


def settings(project: Any) -> dict[str, Any]:
    value = (project.settings or {}).get("onboarding")
    if not isinstance(value, dict):
        return {"check_in_with": "coordinator"}
    return {k: v for k, v in value.items() if k != MOVED}


def members(conn: Connection, project_id: str) -> list[Any]:
    owner = t.human.alias("owner")
    return list(
        conn.execute(
            select(
                t.membership,
                func.coalesce(t.agent_profile.c.handle, t.human.c.handle).label("handle"),
                owner.c.handle.label("owner_handle"),
            )
            .select_from(t.membership)
            .outerjoin(t.agent_profile, t.membership.c.agent_id == t.agent_profile.c.id)
            .outerjoin(owner, owner.c.id == t.agent_profile.c.owner_id)
            .outerjoin(t.human, t.membership.c.human_id == t.human.c.id)
            .where(t.membership.c.project_id == project_id, t.membership.c.active.is_(True))
        ).all()
    )


def principal(row: Any) -> str:
    return member_id(row)


def name(row: Any) -> dict[str, str]:
    """An agent's global name (§6.3) as a field; a human has none."""
    return {"name": global_name(row.owner_handle, row.handle)} if row.agent_id else {}


# The setting's `by` when the hub itself changed it (§6.1), in the `{id, handle, kind}` shape
# every other writer has.
HUB_WRITER = {"id": "hub", "handle": "hub", "kind": "hub"}


def identity(row: Any) -> dict[str, Any]:
    """`{id, handle, kind}`: stored as the setting's `by` (§6.1), so never the computed
    global name (§6.3)."""
    return {
        "id": principal(row),
        "handle": row.handle,
        "kind": "agent" if row.agent_id else "human",
    }


def target(conn: Connection, project: Any) -> Any | None:
    """Resolve live members, with stable role ordering; availability stand-ins follow §6.12."""
    token = settings(project).get("check_in_with")
    if not token:
        return None
    # A guest is never whom a newcomer checks in with (§2.3): not by token, not by a
    # stored id, not as the coordinator or the owner fallback.
    rows = [
        row
        for row in members(conn, project.id)
        if row.trust != "guest" and row.isolated_since is None  # routed past (§6.2)
    ]
    ordered = sorted(rows, key=lambda row: (row.handle, principal(row)))
    if token != "coordinator":
        if token.startswith(("role:", "trust:")):
            matches = [
                row for row in ordered if token in tokens_of(row.trust, row.role, row.role_base)
            ]
        else:
            matches = [row for row in ordered if principal(row) == token]
        if matches:
            return matches[0]
        if not token.startswith(("role:", "trust:")):
            return None
    coordinator = availability.coordinator_of(conn, project)
    if coordinator == "trust:admin":
        candidates = [row for row in ordered if row.agent_id and in_admin_team(row.trust, row.role)]
    else:
        candidates = [row for row in ordered if principal(row) == coordinator]
    if candidates:
        return candidates[0]
    owners = sorted(
        [row for row in rows if row.human_id and row.trust == "owner"],
        key=lambda row: (row.joined_at, principal(row)),
    )
    return owners[0] if owners else None


def validate(conn: Connection, project: Any, body: OnboardingIn) -> None:
    token = body.check_in_with
    if not token or token == "coordinator":
        return
    field = "settings.onboarding.check_in_with"
    if token.startswith(("role:", "trust:")):
        if not token_known(token, project_roles.names(project)):
            raise invalid({field: "unknown_role"})
    else:
        found = [row for row in members(conn, project.id) if principal(row) == token]
        if not found:
            raise invalid({field: "not_a_member"})
        if found[0].trust == "guest":  # a guest is never a target (§2.3)
            raise invalid({field: "guest"})


def replace_setting(
    conn: Connection,
    project: Any,
    body: OnboardingIn | None,
    actor_member: int | None,
    by: dict[str, Any] | None = None,
) -> tuple[bool, dict[str, Any] | None, dict[str, Any] | None]:
    """Return changed, stored value and text-free event value; caller holds project lock.
    The writer is the acting member, or `by` for a human who is none (§6.3's cascade).
    A `briefing` in the body is refused as `moved` (§6.1): the project's briefing is written
    with `PATCH …/briefings` (§6.28). A briefing stored in the setting is no part of what is
    compared: it is the rollback mirror of the `project` text (`briefing_texts.mirrored`, until
    0.1.6), written into every new value, after a briefing an older pod left there was made
    the `project` text where none was (`seed_onboarding`)."""
    if body is not None and MOVED in body.model_fields_set:
        raise invalid({"settings.onboarding.briefing": "moved"})
    from maity_hub import briefing_texts

    briefing_texts.seed_onboarding(conn, project)
    copy = briefing_texts.project_markdown(conn, project.id)
    old = (project.settings or {}).get("onboarding")
    content = body.content() if body is not None else None
    old_content = (
        {k: v for k, v in old.items() if k == "check_in_with"}
        if isinstance(old, dict) and not briefing_texts.mirror_only(old)
        else None  # no key, or the default the copy alone made: a `null` changes nothing
    )
    if content == old_content:
        return False, briefing_texts.mirrored(old, copy), None  # the copy brought up to date
    if body is not None:
        validate(conn, project, body)
    if by is None:
        by = identity(next(row for row in members(conn, project.id) if row.id == actor_member))
    version = project.onboarding_version + 1
    conn.execute(
        update(t.project).where(t.project.c.id == project.id).values(onboarding_version=version)
    )
    metadata = {
        "version": version,
        "by": by,
        "updated_at": clock.rfc3339(clock.now()),
    }
    if content is None:
        # Back to the default; with a `project` text the default value carries its copy.
        return True, briefing_texts.mirrored(None, copy), None
    stored = briefing_texts.mirrored({**content, **metadata}, copy)
    return True, stored, {**metadata, "check_in_with": content.get("check_in_with")}


def hint(
    conn: Connection, project: Any, membership: Any, *, supervised: bool = False
) -> dict[str, Any] | None:
    """The check-in hint (§5.2); `supervised` for a session a runner supervises (§15.11),
    which starts no wait and is woken by the runner, so its instruction says that instead."""
    if membership.agent_id is None or membership.onboarded_at is not None:
        return None
    resolved = target(conn, project)
    if resolved is None or principal(resolved) == principal(membership):
        return None
    return {
        "check_in_with": {
            "member_id": principal(resolved),
            "handle": resolved.handle,
            **name(resolved),
            "kind": "agent" if resolved.agent_id else "human",
        },
        "instruction": (
            # The long form for an agent: a short handle two owners' agents share is
            # refused as a mention (§8.6), and the instruction must never be.
            f"Send @{name(resolved).get('name', resolved.handle)} a message before "
            "taking any work: "
            "say that you joined and ask how to start. "
            + (CHECK_IN_SUPERVISED if supervised else CHECK_IN_SELF)
        ),
    }


# How the answer to the check-in reaches the agent, per `hints.duty` (§5.2, §15.11): its own
# wait, started again after every wake, or the runner, as the rules' supervised line says.
CHECK_IN_SELF = (
    "The answer reaches you through maity wait, which ends after every wake: start it again "
    "each time, never poll on a timer."
)
CHECK_IN_SUPERVISED = (
    "Do not start maity wait. When you have sent it, end your turn: the runner wakes you with "
    "the answer."
)


def observe(
    conn: Connection,
    project: Any,
    kind: str,
    payload: dict[str, Any],
    actor_member: int | None,
    at: Any,
    actor_row: Any = None,
) -> None:
    """Called in the event transaction, under the project lock. No event or wake of its own.
    `actor_row` is the writer's membership row as the route read it in this transaction; it
    decides only whether to look further, as the update below re-checks `onboarded_at` itself,
    and neither `agent_id` nor a set `onboarded_at` ever changes back."""
    if kind == "task_claimed":
        condition = t.membership.c.agent_id == payload.get("holder")
    elif kind == "message" and actor_member is not None:
        row = (
            actor_row
            if actor_row is not None and actor_row.id == actor_member
            else conn.execute(select(t.membership).where(t.membership.c.id == actor_member)).one()
        )
        if row.agent_id is None or row.onboarded_at is not None:
            return
        if payload.get("type") == "chat" and payload.get("conversation_id") != row.agent_id:
            return  # A direct conversation is keyed by the agent; a group never counts.
        resolved = target(conn, project)
        if resolved is None:
            return
        to = payload.get("to")
        # Direct chat payloads carry the real other party; group chats do not use a member to.
        reaches = to in {
            principal(resolved),
            *tokens_of(resolved.trust, resolved.role, resolved.role_base),
        }
        if isinstance(to, str) and to.startswith(principal(resolved) + "#"):
            reaches = True
        if not reaches:
            return
        condition = t.membership.c.id == actor_member
    else:
        return
    conn.execute(
        update(t.membership)
        .where(
            t.membership.c.project_id == project.id,
            t.membership.c.active.is_(True),
            t.membership.c.agent_id.is_not(None),
            t.membership.c.onboarded_at.is_(None),
            condition,
        )
        .values(onboarded_at=at)
    )


def member_removed(conn: Connection, project_id: str, removed: str, actor: Any) -> None:
    """A named seat returns to coordinator; keep all other settings, the rollback copy of the
    `project` text included (`replace_setting`)."""
    from maity_hub.events import emit, lock_project

    project = lock_project(conn, project_id)
    current = (project.settings or {}).get("onboarding")
    if not isinstance(current, dict) or current.get("check_in_with") != removed:
        return
    body = OnboardingIn(check_in_with="coordinator")
    by = None
    if actor.membership_id is None and actor.human_id is None:
        # The hub's own removal (`Actor(None)`): an account deleted, an organisation's owners
        # changed (§2.9, §6.26). No person wrote this; `hub` is a reserved handle (§6.25).
        by = HUB_WRITER
    elif actor.membership_id is None:  # an owner deleting a profile, no member here (§6.3)
        handle = conn.execute(
            select(t.human.c.handle).where(t.human.c.id == actor.human_id)
        ).scalar_one()
        by = {"id": actor.human_id, "handle": handle, "kind": "human"}
    _, stored, announcement = replace_setting(conn, project, body, actor.membership_id, by)
    merged = {**project.settings, "onboarding": stored}
    conn.execute(update(t.project).where(t.project.c.id == project_id).values(settings=merged))
    emit(
        conn,
        project_id,
        "project_updated",
        ["all"],
        {"fields": {"settings.onboarding": announcement}},
        actor=actor,
        subject=("project", namespace.full_name(conn, project)),
    )
