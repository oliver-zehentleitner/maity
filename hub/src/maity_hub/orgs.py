"""Organisations (docs/api.md §6.26): the second kind of namespace owner, a team of humans.

This module is the organisation and its members: the rows, the role rules and the views.
The routes are `routes.orgs`. What an organisation does to the projects it owns (its owners'
hub-kept memberships, transfers) is built on top of this in later changes.

Every change that can alter who owns an organisation runs under the lock on its row
(`lock`), held until commit: two owners who demote each other at once leave one owner.
The row is always locked before any project's, and a human's row (for the count of an
owner's organisations) before an organisation's.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from sqlalchemy import Connection, delete, func, insert, or_, select, update

from maity_hub import avatars, clock, handle_register, handles, limits, namespace, paths
from maity_hub import tables as t
from maity_hub.errors import ApiError, invalid, not_found
from maity_hub.ids import new_id
from maity_hub.plain_text import display_name_ok
from maity_hub.views import ts

if TYPE_CHECKING:
    from maity_hub.access import Membership

ROLES = ("owner", "admin", "member")
PUBLIC_PAGE = ("off", "on")


# --- errors --------------------------------------------------------------------------------


def org_role() -> ApiError:
    """The caller is a member, but its role does not allow the call (§6.26)."""
    return ApiError(
        403, "forbidden", "the role in the organisation does not allow this", {"reason": "org_role"}
    )


def project_moved() -> ApiError:
    """The project changed its owning organisation between the read and its lock, so the new
    organisation's row was not locked first (§6.26): the call is to be made again."""
    return ApiError(
        409,
        "invalid_transition",
        "the project moved to another owner meanwhile: try again",
        {"reason": "project_moved"},
    )


def last_owner(handle: str) -> ApiError:
    return ApiError(
        409,
        "org_last_owner",
        "an organisation keeps at least one owner",
        {"orgs": [handle]},
    )


# --- reading -------------------------------------------------------------------------------


def lock(conn: Connection, org_id: str) -> Any:
    """`SELECT … FOR UPDATE` on the organisation's row, returned as it is now (None for an
    id that names nothing, or an organisation deleted meanwhile)."""
    return conn.execute(
        select(t.org).where(t.org.c.id == org_id, t.org.c.deleted_at.is_(None)).with_for_update()
    ).first()


def lock_for(
    conn: Connection,
    mine: Membership,
    *,
    also: str | None = None,
    orgs_first: bool = True,
    relock: Callable[[Connection, str], Any] | None = None,
) -> Membership:
    """`mine` with its project as read under the project's lock, the organisations' rows locked
    before it (§6.26): the organisation that owned the project when `mine` was read and `also`
    (another organisation the call writes, as a transfer's receiver), each once, in the order
    of their ids. A project that went to another owner between that read and its lock is
    `project_moved` (409): the organisation that owns it now was not locked first, and the call
    is to be made again.

    `orgs_first=False` locks the project alone and asks nothing of its owner: a PATCH that
    renames nothing does not read the namespace (only a rename locks the organisation).
    `relock(conn, project_id)` takes the project's lock, `events.lock_project` unless the route
    passes the one it imported, so that the route's own name stays the one a test replaces.
    The membership row itself is not read again here: a route that needs it read again under
    the locks does so after this (the forge token's removal, `routes.requests._locked`)."""
    if relock is None:
        # Where it is used, as `write_guard.still_carried` imports both: no cycle through them.
        from maity_hub import events

        relock = events.lock_project
    found = mine.project.owner_org_id
    if orgs_first:
        for org_id in sorted(i for i in {found, also} if i is not None):
            lock(conn, org_id)
    locked = replace(mine, project=relock(conn, mine.project.id))
    if orgs_first and locked.project.owner_org_id != found:
        raise project_moved()
    return locked


def find(conn: Connection, human_id: str, handle: str) -> tuple[Any, str]:
    """The organisation `handle` or an alias names (§6.24) and the caller's role in it;
    `not_found` for a handle that names none, and for one the caller is not a member of: the
    routes tell
    nobody which organisations exist (§6.26)."""
    row = conn.execute(
        select(t.org, t.org_member.c.role)
        .join(t.org_member, t.org_member.c.org_id == t.org.c.id)
        .where(
            t.org.c.id == handles.org_id_of(conn, handle),
            t.org.c.deleted_at.is_(None),
            t.org_member.c.human_id == human_id,
        )
    ).first()
    if row is None:
        raise not_found()
    return row, str(row.role)


def view(conn: Connection, org: Any, role: str) -> dict[str, Any]:
    from maity_hub import moderation

    shown = {
        "id": org.id,
        "handle": org.handle,
        "display_name": org.display_name,
        "avatar_url": avatars.urls(conn, [org.id])[org.id],
        "aliases": handles.aliases(conn, [org.id])[org.id],
        "created_at": ts(org.created_at),
        "my_role": role,
        "members_create_projects": bool(org.members_create_projects),
        "public_page": org.public_page,
    }
    held = moderation.view(moderation.hold(conn, "org", org.id))
    return {**shown, "moderation": held} if held is not None else shown


def mine(conn: Connection, human_id: str) -> list[dict[str, Any]]:
    """The organisations the human is a member of, with its role in each."""
    rows = conn.execute(
        select(t.org, t.org_member.c.role)
        .join(t.org_member, t.org_member.c.org_id == t.org.c.id)
        .where(t.org_member.c.human_id == human_id, t.org.c.deleted_at.is_(None))
        .order_by(t.org.c.created_at, t.org.c.id)
    ).all()
    return [view(conn, r, r.role) for r in rows]


def admin_list(
    conn: Connection, q: str | None, suspended: bool | None, after: str | None, limit: int
) -> tuple[list[dict[str, Any]], bool]:
    """The organisations of the instance for `GET /admin/orgs` (§16.10), by handle after
    `after`: `limit` of them and whether more follow. A deleted one is not listed;
    `suspended` is a hold of `suspend` standing on it."""
    o = t.org.c
    hold = (
        select(t.moderation_hold.c.report_id)
        .where(
            t.moderation_hold.c.target_type == "org",
            t.moderation_hold.c.target_id == o.id,
            t.moderation_hold.c.action == "suspend",
        )
        .exists()
    )
    query = select(t.org).where(o.deleted_at.is_(None))
    if q is not None:
        query = query.where(
            or_(
                func.lower(o.handle).contains(q.lower(), autoescape=True),
                func.lower(o.display_name).contains(q.lower(), autoescape=True),
                select(t.handle_alias.c.org_id)
                .where(
                    t.handle_alias.c.org_id == o.id,
                    t.handle_alias.c.live.is_(True),
                    func.lower(t.handle_alias.c.handle).contains(q.lower(), autoescape=True),
                )
                .exists(),
            )
        )
    if suspended is not None:
        query = query.where(hold if suspended else ~hold)
    if after is not None:
        query = query.where(o.handle > after)
    rows = conn.execute(query.order_by(o.handle).limit(limit + 1)).all()
    page = rows[:limit]
    ids = [r.id for r in page]
    owners: dict[str, list[str]] = {i: [] for i in ids}
    for row in conn.execute(
        select(t.org_member.c.org_id, t.human.c.handle)
        .join(t.human, t.human.c.id == t.org_member.c.human_id)
        .where(t.org_member.c.org_id.in_(ids), t.org_member.c.role == "owner")
        .order_by(t.human.c.handle)
    ):
        owners[row.org_id].append(row.handle)
    projects = {
        row.owner_org_id: int(row.n)
        for row in conn.execute(
            select(t.project.c.owner_org_id, func.count().label("n"))
            .where(t.project.c.owner_org_id.in_(ids))
            .group_by(t.project.c.owner_org_id)
        )
    }
    held = {
        row.target_id
        for row in conn.execute(
            select(t.moderation_hold.c.target_id).where(
                t.moderation_hold.c.target_type == "org",
                t.moderation_hold.c.target_id.in_(ids),
                t.moderation_hold.c.action == "suspend",
            )
        )
    }
    items = [
        {
            "id": r.id,
            "handle": r.handle,
            "display_name": r.display_name,
            "created_at": ts(r.created_at),
            "owners": owners[r.id],
            "projects": projects.get(r.id, 0),
            "suspended": r.id in held,
        }
        for r in page
    ]
    return items, len(rows) > limit


def members(conn: Connection, org_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        select(
            t.human.c.id,
            t.human.c.handle,
            t.human.c.display_name,
            t.org_member.c.role,
            t.org_member.c.joined_at,
        )
        .join(t.human, t.human.c.id == t.org_member.c.human_id)
        .where(t.org_member.c.org_id == org_id)
        .order_by(t.org_member.c.joined_at, t.human.c.id)
    ).all()
    urls = avatars.urls(conn, [r.id for r in rows])
    return [
        {
            "id": r.id,
            "handle": r.handle,
            "display_name": r.display_name,
            "avatar_url": urls[r.id],
            "role": r.role,
            "joined_at": ts(r.joined_at),
        }
        for r in rows
    ]


def role_of(conn: Connection, org_id: str, human_id: str) -> str | None:
    found = conn.execute(
        select(t.org_member.c.role).where(
            t.org_member.c.org_id == org_id, t.org_member.c.human_id == human_id
        )
    ).scalar()
    return str(found) if found is not None else None


def owners_count(conn: Connection, org_id: str) -> int:
    return int(
        conn.execute(
            select(func.count())
            .select_from(t.org_member)
            .where(t.org_member.c.org_id == org_id, t.org_member.c.role == "owner")
        ).scalar_one()
    )


def owned_alone(conn: Connection, human_id: str) -> list[str]:
    """The handles of the organisations in which the human is the only owner: what their
    account's deletion would leave without one (§2.9, §6.26)."""
    owners = (
        select(t.org_member.c.org_id)
        .where(t.org_member.c.role == "owner")
        .group_by(t.org_member.c.org_id)
        .having(func.count() == 1)
        .subquery()
    )
    return list(
        conn.execute(
            select(t.org.c.handle)
            .join(t.org_member, t.org_member.c.org_id == t.org.c.id)
            .join(owners, owners.c.org_id == t.org.c.id)
            .where(
                t.org_member.c.human_id == human_id,
                t.org_member.c.role == "owner",
                t.org.c.deleted_at.is_(None),
            )
            .order_by(t.org.c.handle)
        ).scalars()
    )


def lock_all_of(conn: Connection, human_id: str) -> None:
    """The rows of every organisation the human belongs to, in the order of their ids: the
    deletion of an account locks them all (§6.26, "One organisation, one lock")."""
    ids = conn.execute(
        select(t.org_member.c.org_id)
        .where(t.org_member.c.human_id == human_id)
        .order_by(t.org_member.c.org_id)
    ).scalars()
    for org_id in list(ids):
        lock(conn, org_id)


# --- creating and changing -----------------------------------------------------------------


def create(
    conn: Connection, human_id: str, handle: str, display_name: str, limit: int | None
) -> tuple[Any, str]:
    """The organisation, with the caller as its first owner. The human's row is locked for
    the count, so two creations at `limit − 1` give one organisation and one `org_limit`."""
    errors: dict[str, str] = {}
    if not handles.FORMAT.fullmatch(handle):
        errors["handle"] = "invalid"
    elif paths.handle_reserved(handle) or handles.held_for_instance(conn, handle):
        errors["handle"] = "reserved"  # §16.11, or held for the operator's token (§11.4)
    if not display_name_ok(display_name):
        errors["display_name"] = "invalid"
    if errors:
        raise invalid(errors)
    # The human's row first, whatever the cap, and only then the override on their account.
    limits.lock_owner(conn, human_id)
    limits.refuse_over(conn, limits.ORGS, human_id, limit, locked=True)
    org_id = new_id("org")
    # A handle a human gave up stays theirs (§6.24): the register does not know aliases. The
    # reservations were answered above, together with the display name; this takes the lock.
    handles.ensure_free(conn, None, handle)
    if not handle_register.claim(conn, handle, handle_register.ORG, org_id):
        raise invalid({"handle": "taken"})
    now = clock.now()
    conn.execute(
        insert(t.org).values(id=org_id, handle=handle, display_name=display_name, created_at=now)
    )
    conn.execute(
        insert(t.org_member).values(org_id=org_id, human_id=human_id, role="owner", joined_at=now)
    )
    org = conn.execute(select(t.org).where(t.org.c.id == org_id)).one()
    return org, "owner"


def rename(conn: Connection, org: Any, handle: str, caller: Any, *, alias_limit: int) -> None:
    """A new handle under every rule of §6.24; each project of the organisation says so in its
    log and on its ticker (§6.26). The caller holds the organisation's lock."""
    from maity_hub import moderation, project_names, public_projects
    from maity_hub.events import lock_project

    if handle == org.handle:  # a no-op, so no rename for a hold to refuse
        return
    moderation.refuse_held(conn, "org", org.id, "suspend")
    projects = conn.execute(
        select(t.project.c.id).where(t.project.c.owner_org_id == org.id).order_by(t.project.c.id)
    ).scalars()
    old_names = {project: namespace.name_of(conn, project) for project in projects}
    handles.rename(conn, org.id, None, handle, alias_limit=alias_limit)
    for project, old in old_names.items():
        own = conn.execute(
            select(t.membership.c.id).where(
                t.membership.c.project_id == project,
                t.membership.c.human_id == caller.human_id,
                t.membership.c.active.is_(True),
            )
        ).scalar()
        actor = caller.actor(own) if own is not None else None
        by = caller.principal_id if own is not None else None
        lock_project(conn, project)  # after the organisation's row, as everywhere
        project_names.withdraw_open(conn, project, actor, "the organisation was renamed")
        row = conn.execute(select(t.project).where(t.project.c.id == project)).one()
        fields = {"owner": namespace.owner_of(conn, row)}
        project_names.announce(conn, project, old, fields, actor, by)
    public_projects.touch_of_org(conn, org.id)  # each page moves to its new address (§16.9)


def change_settings(
    conn: Connection, org: Any, fields: dict[str, Any], caller: Any, *, alias_limit: int
) -> Any:
    """`handle`, `display_name`, `members_create_projects`, `public_page`, as the owner sent
    them; a rename within `alias_limit` (`max_aliases`, §16.5)."""
    values: dict[str, Any] = {}
    nulled = {name: "invalid" for name, value in fields.items() if value is None}
    if nulled:  # a field that is sent is a value: `null` does not mean "leave it"
        raise invalid(nulled)
    if "handle" in fields:
        rename(conn, org, fields["handle"], caller, alias_limit=alias_limit)
    if "display_name" in fields:
        if not display_name_ok(fields["display_name"]):
            raise invalid({"display_name": "invalid"})
        values["display_name"] = fields["display_name"]
    if "members_create_projects" in fields:
        values["members_create_projects"] = bool(fields["members_create_projects"])
    if "public_page" in fields:
        if fields["public_page"] not in PUBLIC_PAGE:
            raise invalid({"public_page": "invalid"})
        if fields["public_page"] == "on":  # a suspended organisation's page stays off (§16.8)
            from maity_hub import moderation

            moderation.refuse_held(conn, "org", org.id, "suspend")
        values["public_page"] = fields["public_page"]
    if values:
        conn.execute(update(t.org).where(t.org.c.id == org.id).values(**values))
        from maity_hub import public_pages

        public_pages.touch(conn, "organisation", org.id)
    return conn.execute(select(t.org).where(t.org.c.id == org.id)).one()


def set_role(
    conn: Connection, org: Any, actor_role: str, human_id: str, role: str, by: str | None = None
) -> dict[str, Any]:
    """An owner sets any role of anyone; an admin moves a member or admin between `member`
    and `admin`. The last owner is never demoted (`org_last_owner`)."""
    if role not in ROLES:
        raise invalid({"role": "invalid"})
    current = role_of(conn, org.id, human_id)
    if current is None:
        raise not_found()
    if actor_role == "member":
        raise org_role()
    if actor_role == "admin" and (current == "owner" or role == "owner"):
        raise org_role()
    if current == "owner" and role != "owner" and owners_count(conn, org.id) <= 1:
        raise last_owner(org.handle)
    if current != role:
        from maity_hub import org_invitations, org_projects

        conn.execute(
            update(t.org_member)
            .where(t.org_member.c.org_id == org.id, t.org_member.c.human_id == human_id)
            .values(role=role)
        )
        org_invitations.withdraw_by_inviter(conn, org.id, human_id, role)
        if current != "owner" and role == "owner":  # the hub keeps them owners of its projects
            org_projects.keep_in_all(conn, org.id, human_id, by)
        elif current == "owner" and role != "owner":
            org_projects.release_in_all(conn, org.id, human_id)
    return next(m for m in members(conn, org.id) if m["id"] == human_id)


def remove_member(
    conn: Connection, org: Any, actor_id: str, actor_role: str, human_id: str
) -> None:
    """An owner removes anyone, an admin a member or admin, everyone leaves for themselves.
    The last owner may neither be removed nor leave (`org_last_owner`)."""
    current = role_of(conn, org.id, human_id)
    if current is None:
        raise not_found()
    if human_id != actor_id and (
        actor_role == "member" or (actor_role == "admin" and current == "owner")
    ):
        raise org_role()
    if current == "owner" and owners_count(conn, org.id) <= 1:
        raise last_owner(org.handle)
    from maity_hub import org_invitations, org_projects

    conn.execute(
        delete(t.org_member).where(
            t.org_member.c.org_id == org.id, t.org_member.c.human_id == human_id
        )
    )
    org_invitations.withdraw_by_inviter(conn, org.id, human_id, None)
    if current == "owner":  # and the memberships the hub kept for them end or fall back
        org_projects.release_in_all(conn, org.id, human_id)


def delete_org(conn: Connection, org: Any, confirm: object) -> None:
    """End the organisation: its members go, and the memberships the hub kept for its owners
    with them, its open invitations are withdrawn, the row stays with `deleted_at` and its
    handle stays taken for good (§6.26). Only while it owns no project that is not archived:
    `namespace_owner`, naming them; an archived one stays archived under its name."""
    from maity_hub import org_invitations, org_projects, project_names, public_projects

    if confirm != org.handle:
        raise invalid({"confirm": "mismatch"})
    open_projects = [p.id for p in org_projects.projects_of(conn, org.id) if p.state != "archived"]
    if open_projects:
        raise ApiError(
            409,
            "namespace_owner",
            "the organisation owns a project that is not archived: transfer or archive it first",
            {"projects": sorted(namespace.full_names(conn, open_projects).values())},
        )
    org_invitations.withdraw_all(conn, org.id, "org_deleted")
    project_names.withdraw_into(conn, org.id, "org_deleted")  # nothing moves into a deleted one
    owners = org_projects.owners_of(conn, org.id)
    # The members go first: the `member_updated` of a seat that ends must not say `org_owner`.
    conn.execute(delete(t.org_member).where(t.org_member.c.org_id == org.id))
    for human_id in owners:
        org_projects.release_in_all(conn, org.id, human_id)
    avatars.remove_upload(conn, org.id)  # the avatar goes with the organisation (§6.26)
    conn.execute(update(t.org).where(t.org.c.id == org.id).values(deleted_at=clock.now()))
    public_projects.touch_of_org(conn, org.id)  # a deleted organisation's projects have no page
