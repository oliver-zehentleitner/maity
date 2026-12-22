"""Projects in their owner's namespace (docs/api.md §6.25).

A project is addressed as `<owner>/<slug>`: the namespace owner's handle and the slug. Every
project route is `/projects/{owner}/{slug}/…`; `ProjectRoute` hands the route the two as one
`slug` path parameter, the full name, so that a route and its dependencies resolve the
project from one value. `resolve` finds the project by the owner, then the pair of the
owner's id and the slug among every project's current name and aliases.

A slug is never a literal word after `{slug}` in a route (`ROUTE_WORDS`) nor a project view of
the dashboard (§16.11), so that `/<owner>/<word>` stays free.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Coroutine, Iterable
from datetime import timedelta
from typing import Any

from fastapi import Request, Response
from fastapi.routing import APIRoute
from sqlalchemy import Connection, delete, func, insert, inspect, select

from maity_hub import clock, paths, ratelimit
from maity_hub import tables as t
from maity_hub.chunks import chunks
from maity_hub.errors import ApiError

PREFIX = "/api/v1/projects/"
# A project's aliases (§6.25), as a handle's (§6.24): at most 8, and renames and transfers
# together at most 3 per 24 hours per project.
CHANGES_PER_DAY = 3
DAY_SECONDS = 24 * 3600
# A project's full name `<owner>/<slug>`, the whole text: use `fullmatch`. `\Z`, not `$`, so
# that even a `match` never passes a trailing newline ("a/b\n" names no project).
FULL_NAME = re.compile(r"\A([a-z0-9][a-z0-9-]{1,30})/([a-z0-9][a-z0-9-]{1,62})\Z")


class ProjectRoute(APIRoute):
    """A route under `/projects/{owner}/{slug}`: its `slug` path parameter becomes the full
    name `<owner>/<slug>` before the dependencies and the endpoint read it.

    A route under `/api/v1/projects/{owner}/{slug}` that is not one of `access.OUTSIDE_READS`
    for the request's method first passes `access.gate`: a public project's outsider is
    answered `not_found` there, before FastAPI reads the body or the query (§2.3), an owner of
    an agent or a runner in it too unless the route is one of `access.OWNER_CALLS` (§1.3). One
    of `access.PUBLIC_REPOSITORY_READS` passes the gate too, which opens it to an outsider only
    while the project's stored `repository_public` is true, the instance's token serves the
    project's namespace (the operator's own, §11.4), and the forge's answer on the repository,
    asked live when the kept one is too old, says it is public, all before the query is read."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        inner = super().get_route_handler()
        from maity_hub import access  # access resolves projects through this module

        # The route's template as the app serves it. FastAPI keeps an included router behind
        # its own object (hub/context/namespace.md), so `self.path` is the router's own path,
        # below the prefix `access.API` the API's routers are included with; a FastAPI that
        # copied the route on inclusion gave it the prefix. Both name one template here, so
        # the gate holds on either: reading `self.path` alone left every project route
        # ungated under FastAPI 0.159.
        path = self.path if self.path.startswith(access.API + "/") else access.API + self.path
        below = path.startswith(access.API_PROJECT + "/")
        project_route = path == access.API_PROJECT or below
        readable = frozenset(m for m, p in access.OUTSIDE_READS if p == path)
        owned = frozenset(m for m, p in access.OWNER_CALLS if p == path)
        joining = frozenset(m for m, p in access.OUTSIDE_JOINS if p == path)
        conditional = frozenset(m for m, p in access.PUBLIC_REPOSITORY_READS if p == path)

        async def handler(request: Request) -> Response:
            params = request.scope.get("path_params") or {}
            if "owner" in params and "slug" in params:
                params = dict(params)
                params["slug"] = f"{params.pop('owner')}/{params['slug']}"
                request.scope["path_params"] = params
            if project_route and request.method in conditional:
                await access.gate(request, public_repository_read=True)
            elif project_route and request.method not in readable:
                await access.gate(
                    request, request.method in owned, outside_join=request.method in joining
                )
            return await inner(request)

        return handler


def route_words(paths: Iterable[str]) -> frozenset[str]:
    """Every literal segment that follows `{owner}/{slug}` in a project route: a slug is never
    one of them (§6.25), so an old path never reads as a new one."""
    marker = "/projects/{owner}/{slug}/"
    words = set()
    for path in paths:
        _, found, rest = path.partition(marker)
        if found:
            first = rest.split("/", 1)[0]
            if first and not first.startswith("{"):
                words.add(first)
    return frozenset(words)


# The route words when the namespace came (§6.25), a floor under what the routes say: a
# word stays reserved even if its route were ever left out of the schema.
ROUTE_WORDS = frozenset(
    {
        "attachments", "banner", "briefings", "claim-requests", "contribution", "conversations",
        "credentials",
        "events", "forge", "invitations", "joins", "jour-fixe", "keep-the-why", "limits", "logo",
        "me", "members", "memory", "messages", "outsiders", "placements", "probe", "repository",
        "requests",
        "roles", "rules", "runners", "swarm", "takeovers", "tasks", "ticker", "transfer",
    }
)  # fmt: skip


def app_words(app: Any) -> frozenset[str]:
    """`route_words` of the running app, read once from its schema's paths (FastAPI keeps
    included routers behind its own objects; the schema lists every path flat)."""
    words = getattr(app.state, "namespace_words", None)
    if words is None:
        words = ROUTE_WORDS | paths.PROJECT_VIEWS | route_words(app.openapi().get("paths", {}))
        app.state.namespace_words = words
    return words


def owner_values(owner_id: str) -> dict[str, Any]:
    """The owner columns of a `project` or `project_alias` row for the namespace owner
    `owner_id`, a human's or an organisation's: `owner_id` and the one foreign key of its kind
    (§6.26, `tables.OWNER_SHAPE`)."""
    human = owner_id.startswith("hum-")
    return {
        "owner_id": owner_id,
        "owner_human_id": owner_id if human else None,
        "owner_org_id": None if human else owner_id,
    }


def join_owner(query: Any, table: Any = t.project) -> Any:
    """`query`, which has `table` (`project` or `project_alias`) among its tables or is that
    table, with the row's owner, a human or an organisation, joined: use `owner_handle()` for
    its handle."""
    return query.outerjoin(t.human, t.human.c.id == table.c.owner_human_id).outerjoin(
        t.org, t.org.c.id == table.c.owner_org_id
    )


def owner_handle() -> Any:
    """The handle of the namespace owner joined by `join_owner`: a human's or an organisation's."""
    return func.coalesce(t.human.c.handle, t.org.c.handle)


def resolve_owner(conn: Connection, handle: str) -> str | None:
    """The id a namespace owner's handle names (§6.25): a human's or an organisation's
    (§6.26), by the current handle or an alias (§6.24), so that `<old
    handle>/<slug>` keeps reaching the project after a rename; a deleted one's still names
    its archived projects."""
    from maity_hub import handles

    human = handles.human_id_of(conn, handle)
    if human is not None:
        return human
    return handles.org_id_of(conn, handle)


def resolve(conn: Connection, full_name: str) -> Any | None:
    """The project row `<owner>/<slug>` names: by its current name or one of its aliases. At
    most one matches, since a full name once used belongs to one project (§6.25). The whole
    text must be the name; anything else, a project id included, names none."""
    found = FULL_NAME.fullmatch(full_name)
    if found is None:
        return None
    owner_id = resolve_owner(conn, found[1])
    if owner_id is None:
        return None
    slug = found[2]
    row = conn.execute(
        select(t.project).where(t.project.c.owner_id == owner_id, t.project.c.slug == slug)
    ).first()
    if row is not None:
        return row
    project_id = conn.execute(
        select(t.project_alias.c.project_id).where(
            t.project_alias.c.owner_id == owner_id, t.project_alias.c.slug == slug
        )
    ).scalar()
    if project_id is None:
        return None
    return conn.execute(select(t.project).where(t.project.c.id == project_id)).first()


def resolve_known(conn: Connection, full_name: str, project_id: str | None) -> Any | None:
    """`resolve(conn, full_name)`, read now on `conn`, for a caller that knows which project
    the name named a moment ago (`project_id`; an agent's project route, whose authentication
    resolved it, `Caller.project_id_named`). The id is a hint only, never the answer: one
    statement reads that project's row where `full_name` is its current name, its owner's
    current handle and its slug, which is exactly the row `resolve` finds for such a name (a
    handle is one owner's and a slug one project's in a namespace, §6.24, §6.25). When it
    matches nothing (the name is an alias, the project was renamed or transferred since, or
    there was no hint) the name is resolved in full. So the row is always the one the name
    means in this transaction, with its settings as they are now, and never one read before
    it (hub/context/auth.md 9157690d)."""
    found = FULL_NAME.fullmatch(full_name) if project_id is not None else None
    if found is not None:
        row = conn.execute(
            select(t.project)
            .select_from(join_owner(t.project))
            .where(
                t.project.c.id == project_id,
                t.project.c.slug == found[2],
                owner_handle() == found[1],
            )
        ).first()
        if row is not None:
            return row
    return resolve(conn, full_name)


def owner_of(conn: Connection, project: Any) -> dict[str, str]:
    """`{id, handle}` of the project's namespace owner, by its current handle."""
    handle = conn.execute(
        select(owner_handle())
        .select_from(join_owner(t.project))
        .where(t.project.c.id == project.id)
    ).scalar_one()
    return {"id": project.owner_id, "handle": handle}


def current_handle(conn: Connection, owner_id: str) -> str | None:
    """The current handle of a namespace owner, a human's or an organisation's (§6.26)."""
    table = t.human if owner_id.startswith("hum-") else t.org
    handle = conn.execute(select(table.c.handle).where(table.c.id == owner_id)).scalar()
    return None if handle is None else str(handle)


def full_name(conn: Connection, project: Any) -> str:
    """`<owner handle>/<slug>`: computed, never stored, so it follows a rename (§6.25)."""
    return f"{owner_of(conn, project)['handle']}/{project.slug}"


def name_of(conn: Connection, project_id: str) -> str:
    """The full name of the project with this id (§6.25)."""
    return full_names(conn, [project_id])[project_id]


def aliases_of(conn: Connection, project_id: str) -> list[str]:
    """The project's earlier full names, oldest first, each with its owner's current handle
    (an owner's own handle aliases resolve anyway, §6.24)."""
    return aliases_by(conn, [project_id])[project_id]


def full_names(conn: Connection, project_ids: Iterable[str]) -> dict[str, str]:
    """project id → full name, for lists: one query for every `chunks.CHUNK` ids, so a list
    over every project with a public page (`/explore`, which no quota bounds) stays below the
    engine's limit on bound parameters."""
    names: dict[str, str] = {}
    for ids in chunks(project_ids):
        rows = conn.execute(
            select(t.project.c.id, t.project.c.slug, owner_handle().label("handle"))
            .select_from(join_owner(t.project))
            .where(t.project.c.id.in_(ids))
        )
        names.update({row.id: f"{row.handle}/{row.slug}" for row in rows})
    return names


def taken(conn: Connection, owner_id: str, slug: str, project_id: str | None = None) -> bool:
    """Whether `slug` is the current name or an alias of a project in `owner_id`'s namespace,
    other than `project_id` (which may take back its own alias, §6.25).

    Every caller is about to claim the slug, so the namespace owner's row is locked first:
    a project's slug and an alias live in two tables, and no constraint keeps a create of
    `s` from racing a rename away from `s`, which writes `s` as an alias."""
    if owner_id.startswith("org-"):  # an organisation's namespace: its row, as every change of it
        conn.execute(select(t.org.c.id).where(t.org.c.id == owner_id).with_for_update()).first()
    else:
        conn.execute(select(t.human.c.id).where(t.human.c.id == owner_id).with_for_update()).first()
    current = conn.execute(
        select(t.project.c.id).where(t.project.c.owner_id == owner_id, t.project.c.slug == slug)
    ).scalar()
    if current is not None and current != project_id:
        return True
    alias = conn.execute(
        select(t.project_alias.c.project_id).where(
            t.project_alias.c.owner_id == owner_id, t.project_alias.c.slug == slug
        )
    ).scalar()
    return alias is not None and alias != project_id


def aliases_by(conn: Connection, project_ids: Iterable[str]) -> dict[str, list[str]]:
    """project id → `aliases_of`, in one query, for lists."""
    ids = list(set(project_ids))
    found: dict[str, list[str]] = {i: [] for i in ids}
    if not ids:
        return found
    rows = conn.execute(
        select(
            t.project_alias.c.project_id,
            t.project_alias.c.slug,
            owner_handle().label("handle"),
        )
        .select_from(join_owner(t.project_alias, t.project_alias))
        .where(t.project_alias.c.project_id.in_(ids))
        .order_by(t.project_alias.c.id)
    ).all()
    for row in rows:
        found[row.project_id].append(f"{row.handle}/{row.slug}")
    return found


def check_change(
    conn: Connection, project: Any, owner_id: str, slug: str, *, alias_limit: int
) -> None:
    """Before a rename or a transfer to `owner_id`/`slug` (§6.25): the slug free in that
    namespace (the project may take back its own alias), the alias the change adds within
    `alias_limit` (`max_aliases`, §16.5), and the project's changes within `CHANGES_PER_DAY`."""
    if taken(conn, owner_id, slug, project.id):
        raise ApiError(
            400, "invalid", "the slug is taken in that namespace", {"fields": {"slug": "taken"}}
        )
    back = _own_alias(conn, project.id, owner_id, slug)
    given_up = _own_alias(conn, project.id, project.owner_id, project.slug)
    names = aliases_of(conn, project.id)
    after = len(names) - (back is not None) + (given_up is None)
    # Only a change that adds a name is refused: taking one back never adds one, so it stays
    # possible, also for a project over a lowered value, which keeps every alias (§16.5).
    if after > alias_limit and after > len(names):
        raise ApiError(
            409,
            "alias_limit",
            f"a project keeps at most {alias_limit} former names",
            {"limit": alias_limit, "aliases": names},
        )
    _check_rate(conn, project.id)


def _own_alias(conn: Connection, project_id: str, owner_id: str, slug: str) -> int | None:
    found: int | None = conn.execute(
        select(t.project_alias.c.id).where(
            t.project_alias.c.project_id == project_id,
            t.project_alias.c.owner_id == owner_id,
            t.project_alias.c.slug == slug,
        )
    ).scalar()
    return found


def _check_rate(conn: Connection, project_id: str) -> None:
    """`rate_limited` past `CHANGES_PER_DAY` renames and transfers in 24 hours, counted from
    the `project_updated` events that changed the full name: the log is the record."""
    now = clock.now()
    since = now - timedelta(seconds=DAY_SECONDS)
    rows = conn.execute(
        select(t.event.c.at, t.event.c.payload)
        .where(
            t.event.c.project_id == project_id,
            t.event.c.kind == "project_updated",
            t.event.c.at > since,
        )
        .order_by(t.event.c.seq)
    ).all()
    changes = [r.at for r in rows if "full_name" in ((r.payload or {}).get("fields") or {})]
    ratelimit.refuse_if_full(changes, CHANGES_PER_DAY, timedelta(seconds=DAY_SECONDS), now)


def move(conn: Connection, project: Any, owner_id: str, slug: str) -> None:
    """Give the project the name `owner_id`/`slug`: the name given up becomes an alias,
    and a name taken back leaves the aliases (§6.25). `check_change` came first."""
    back = _own_alias(conn, project.id, owner_id, slug)
    if back is not None:
        conn.execute(delete(t.project_alias).where(t.project_alias.c.id == back))
    if _own_alias(conn, project.id, project.owner_id, project.slug) is None:
        conn.execute(
            insert(t.project_alias).values(
                project_id=project.id,
                **owner_values(project.owner_id),
                slug=project.slug,
                created_at=clock.now(),
            )
        )
    conn.execute(
        t.project.update()
        .where(t.project.c.id == project.id)
        .values(**owner_values(owner_id), slug=slug)
    )
    if project.owner_org_id is not None:  # its page no longer lists the project under this name
        from maity_hub import public_pages

        public_pages.touch(conn, "organisation", project.owner_org_id)


def namespace_owner_of(conn: Connection, human_id: str, project_ids: Iterable[str]) -> None:
    """`namespace_owner` (409) when `human_id` is the namespace owner of any of
    `project_ids`: no demotion below owner, no removal, no account deletion (§6.25)."""
    ids = list(project_ids)
    if not ids:
        return
    # The namespace owner, or an owner of the organisation that owns the project (§6.26):
    # the organisation's owners stay owners of its projects collectively, one by one.
    owns_org = select(t.org_member.c.org_id).where(
        t.org_member.c.human_id == human_id, t.org_member.c.role == "owner"
    )
    rows = conn.execute(
        select(t.project.c.id).where(
            (t.project.c.owner_id == human_id) | t.project.c.owner_org_id.in_(owns_org),
            t.project.c.id.in_(ids),
        )
    ).scalars()
    names = sorted(full_names(conn, rows).values())
    if names:
        raise ApiError(
            409,
            "namespace_owner",
            "the project's namespace owner stays an owner: transfer the project first",
            {"projects": names},
        )


ALIAS_HOLDER = "project alias"  # how `reserved_holders` names an alias; migrate adds its remedy


def reserved_holders(conn: Connection) -> list[str]:
    """Who already holds a word that §16.11 reserves: a handle that is a reserved first
    segment, a slug that is a project view or a route word, or a project alias that is a word
    owning the second segment (`paths.SECOND_SEGMENT_WORDS`, today `agents`). A release that
    reserves such a word does not go on; the operator renames a handle or a slug first and
    deletes such an alias by hand, since an alias cannot be renamed. Its old dashboard address
    is a page of the hub's own, never the project, while the API would still resolve it.
    An alias that holds any other reserved word is not named: that word is a third segment
    only (after `{slug}`), no page or route answers in the alias's place and no project can
    take the word, so it stays and keeps leading to its project (§16.11, "When the list
    grows"). Tables an older schema does not have yet are skipped."""
    present = set(inspect(conn).get_table_names())
    found: list[str] = []
    if "human" in present:
        found += [
            f"handle {handle!r}"
            for handle in conn.execute(select(t.human.c.handle)).scalars()
            if handle in paths.RESERVED_FIRST
        ]
    if "org" in present:  # an organisation's handle is held to the same words (§6.26)
        found += [
            f"organisation handle {handle!r}"
            for handle in conn.execute(select(t.org.c.handle)).scalars()
            if handle in paths.RESERVED_FIRST
        ]
    slugs = ROUTE_WORDS | paths.PROJECT_VIEWS
    if t.project.name in present:
        found += [
            f"slug {slug!r}"
            for slug in conn.execute(select(t.project.c.slug)).scalars()
            if slug in slugs
        ]
    if t.project_alias.name in present:
        found += [
            f"{ALIAS_HOLDER} {slug!r}"
            for slug in conn.execute(select(t.project_alias.c.slug)).scalars()
            if slug in paths.SECOND_SEGMENT_WORDS
        ]
    return sorted(found)


def kept_holders(conn: Connection) -> list[str]:
    """Who holds a handle that §16.11 keeps from new claims only: one of five characters or
    fewer, or a product word (`paths.kept_from_new_claims`, the length bound included). They
    keep it, its page and its alias, so this names them and stops nothing. Two differences from
    that rule stay here: a reserved first segment is `reserved_holders`' to name, and
    `lt-<digits>` is not named although the rule keeps it, since the load-test seed's own
    accounts hold such handles. Tables an older schema does not have yet are skipped."""
    present = set(inspect(conn).get_table_names())
    found: list[str] = []
    for table, label in ((t.human, "handle"), (t.org, "organisation handle")):
        if table.name in present:
            found += [
                f"{label} {handle!r}"
                for handle in conn.execute(select(table.c.handle)).scalars()
                if handle not in paths.RESERVED_FIRST
                and paths.LOADTEST_HANDLE.fullmatch(handle) is None
                and paths.kept_from_new_claims(handle)
            ]
    return sorted(found)
