"""Runners as their owners, the projects and the runners themselves see them
(docs/api.md §15.2–15.4, §15.8).

A runner is a caller of its own, owned by a human; its presence is computed
like a member's (§5.3) from its last call and its open long-poll, never
stored. Attaching a runner to a project is a row of its own and the only way
a runner comes to read anything of the project. The routes are in
`routes/runners.py` (humans) and `routes/runner.py` (the runner).
"""

from __future__ import annotations

import fnmatch
from collections.abc import Callable, Iterable
from typing import Any

from sqlalchemy import Connection, insert, or_, select, update

from maity_hub import clock, events, listening, namespace
from maity_hub import tables as t
from maity_hub.events import Actor
from maity_hub.ids import new_id
from maity_hub.scopes import has_scope
from maity_hub.seen import presence_by_age
from maity_hub.views import ts


def listening_key(runner_id: str) -> str:
    """The runner's long-poll registers under this key (§15.8)."""
    return f"runner:{runner_id}"


def audience(runner_id: str) -> str:
    """The audience token that names one runner (§15.10)."""
    return f"runner:{runner_id}"


def attached_project_ids(conn: Connection, runner_id: str) -> list[str]:
    return list(
        conn.execute(
            select(t.runner_attachment.c.project_id)
            .where(
                t.runner_attachment.c.runner_id == runner_id,
                t.runner_attachment.c.active.is_(True),
            )
            .order_by(t.runner_attachment.c.project_id)
        ).scalars()
    )


def event_project_ids(conn: Connection, runner_id: str) -> list[str]:
    """Where the runner's stream looks: every project it was ever attached to. An event
    names the runner only while it concerns it, so a detached project still delivers
    what was addressed to the runner then, `runner_detached` included."""
    return list(
        conn.execute(
            select(t.runner_attachment.c.project_id)
            .where(t.runner_attachment.c.runner_id == runner_id)
            .distinct()
            .order_by(t.runner_attachment.c.project_id)
        ).scalars()
    )


def human_actor(conn: Connection, project_id: str, human_id: str | None) -> Actor | None:
    """The human as an event's actor in one project: their membership there, else the
    human who is no member (§8.1)."""
    if human_id is None:
        return None
    membership_id = _membership_id(conn, project_id, human_id)
    if membership_id is None:
        return Actor(membership_id=None, via="cookie", human_id=human_id)
    return Actor(membership_id=membership_id, via="cookie")


# The calling human's actor given their active membership in the project, or None for none:
# the route's `Caller` with its session and credential. A callable, so the membership is read
# here, under the project's lock, and this module needs nothing of `auth.caller`.
ActorOf = Callable[[int | None], Actor]


def caller_actor(conn: Connection, project_id: str, human_id: str, actor_of: ActorOf) -> Actor:
    """The calling human's actor in the project, their membership read now. Called under the
    project's lock, so it names the membership the locked decision saw: an outsider who
    became a member just before the lock is named as the member (§8.1)."""
    return actor_of(_membership_id(conn, project_id, human_id))


def _membership_id(conn: Connection, project_id: str, human_id: str) -> int | None:
    found: int | None = conn.execute(
        select(t.membership.c.id).where(
            t.membership.c.project_id == project_id,
            t.membership.c.human_id == human_id,
            t.membership.c.active.is_(True),
        )
    ).scalar()
    return found


def administers(conn: Connection, project_id: str, human_id: str) -> bool:
    """`members:admin` in the project, read now (an enrollment's `attach` is checked twice)."""
    row = conn.execute(
        select(t.membership.c.trust, t.membership.c.role, t.membership.c.role_base).where(
            t.membership.c.project_id == project_id,
            t.membership.c.human_id == human_id,
            t.membership.c.active.is_(True),
        )
    ).first()
    return row is not None and has_scope(row.trust, row.role_base, "human", "members:admin")


def owner_is_member(conn: Connection, project_id: str, owner_id: str | None) -> bool:
    """Whether the runner's owner holds an active membership in the project."""
    return owner_id is not None and _membership_id(conn, project_id, owner_id) is not None


def repository_for(conn: Connection, project: Any, owner_id: str | None) -> str | None:
    """The project's repository URL as a runner owned by `owner_id` reads it (§15.8): `null`
    to a runner whose owner is no member of the project while the hub's last look did not find
    the repository public, since an outsider never reads that URL (§2.3; the contract
    arbiter's ruling of 2026-11-29 on tsk-s80r0zyp5ya3, Q1). `project` carries `id`,
    `repository_url` and `repository_public`."""
    url: str | None = project.repository_url
    if project.repository_public is True or owner_is_member(conn, project.id, owner_id):
        return url
    return None


def may_attach(conn: Connection, project: Any, human_id: str) -> bool:
    """Whether the human may attach a runner of their own to the project now (§15.4, "The
    runner's owner chooses its projects"): the right to place an agent of their own there —
    `members:admin`, or trust `member` while `policy.member_agents` is `on`, or, for a human
    who is no member, the project taking outsiders' agents (`outsiders.joins_open`)."""
    from maity_hub import outsiders  # it reads the public pages' modules at call time

    row = conn.execute(
        select(t.membership.c.trust, t.membership.c.role_base).where(
            t.membership.c.project_id == project.id,
            t.membership.c.human_id == human_id,
            t.membership.c.active.is_(True),
        )
    ).first()
    if row is None:
        # Not a person the project's admins blocked (§3.1, "The outsiders of a project").
        return outsiders.joins_open(conn, project) and (
            outsiders.blocked(conn, project.id, human_id) is None
        )
    if has_scope(row.trust, row.role_base, "human", "members:admin"):
        return True
    return bool(row.trust == "member" and project.member_agents == "on")


def close_outsiders(conn: Connection, project_id: str, actor: Actor | None) -> None:
    """When the project no longer takes outsiders' agents (`outsiders.joins_open`: the opt-in
    withdrawn, or no longer public for outsiders), every active attachment of a runner whose
    owner is no member closes, as a detach by the hub, and its placements end the uniform way
    (`detached`): the contract arbiter's ruling of 2026-11-29 on tsk-s80r0zyp5ya3, Q3 (§15.4,
    "A runner whose owner is no member"). A member's attachment stays (stay-plus-check)."""
    from maity_hub import outsiders

    project = conn.execute(select(t.project).where(t.project.c.id == project_id)).one()
    if outsiders.joins_open(conn, project):
        return
    _close_attached_as_outsider(conn, project_id, actor)


def close_outsider(conn: Connection, project_id: str, owner_id: str, actor: Actor | None) -> None:
    """The project's admins blocked the outsider `owner_id` (§3.1, "The outsiders of a
    project"): every active attachment of a runner of theirs made while they were no member
    closes as `close_outsiders` closes them, a detach by the hub with its placements ending
    `detached`, whether or not the project still takes outsiders' agents (§15.4, "A runner
    whose owner is no member"). Another owner's attachment is untouched."""
    _close_attached_as_outsider(conn, project_id, actor, t.runner.c.owner_id == owner_id)


def _close_attached_as_outsider(
    conn: Connection, project_id: str, actor: Actor | None, *where: Any
) -> None:
    """Close each active attachment of the project `where` selects whose runner's owner is no
    member and made it while no member; a member's attachment stays (stay-plus-check)."""
    from maity_hub import placements

    rows = conn.execute(
        select(
            t.runner_attachment.c.runner_id,
            t.runner_attachment.c.attached_at,
            t.runner.c.owner_id,
        )
        .join(t.runner, t.runner.c.id == t.runner_attachment.c.runner_id)
        .where(
            t.runner_attachment.c.project_id == project_id,
            t.runner_attachment.c.active.is_(True),
            *where,
        )
        .order_by(t.runner_attachment.c.runner_id)
    ).all()
    for found in rows:
        if owner_is_member(conn, project_id, found.owner_id):
            continue
        # A member's attachment stays when its owner leaves (§15.4), also past a later policy
        # write that runs this sweep (review A2884 P2b): only an attachment its owner made as
        # an outsider closes.
        if _attached_as_member(conn, project_id, found.owner_id, found.attached_at):
            continue
        if detach(conn, project_id, found.runner_id, None) is not None:
            placements.detached(conn, project_id, found.runner_id, actor, None)


def _attached_as_member(
    conn: Connection, project_id: str, owner_id: str | None, attached_at: Any
) -> bool:
    """Whether the runner's owner held a membership of the project when the attachment was
    made: one joined by then and not removed before it."""
    if owner_id is None:
        return False
    m = t.membership.c
    found = conn.execute(
        select(m.id)
        .where(
            m.project_id == project_id,
            m.human_id == owner_id,
            m.joined_at <= attached_at,
            or_(m.removed_at.is_(None), m.removed_at >= attached_at),
        )
        .limit(1)
    ).first()
    return found is not None


def presence(row: Any, is_listening: bool) -> str:
    """Every call writes the runner's `last_seen_at` (`auth/caller`), so it is the latest call."""
    if is_listening:
        return "online"
    if row.last_seen_at is None:
        return "offline"
    return presence_by_age(clock.now() - row.last_seen_at)


def latest_credential(conn: Connection, runner_id: str) -> Any:
    return conn.execute(
        select(t.runner_credential)
        .where(t.runner_credential.c.runner_id == runner_id)
        .order_by(t.runner_credential.c.created_at.desc(), t.runner_credential.c.id.desc())
        .limit(1)
    ).first()


def lock(conn: Connection, *where: Any) -> list[Any]:
    """Lock the runners `where` selects, and before them their unrevoked credentials, each in
    the order of their ids; returns the runners' rows, read under their locks.

    Credential, then runner, is the order every authenticated runner call takes the two rows
    in (`auth/caller.py`, `hello`). A change of a runner that holds its row and then revokes
    or rewrites its credential would otherwise wait for a runner's call that holds the
    credential and waits for the runner row: a deadlock on PostgreSQL and MariaDB.

    The runners' ids are read first, without a lock, and the credentials then locked by that
    list of ids. A locking read with the runners as a subquery reads them in a snapshot of
    its own, and MariaDB with `innodb_snapshot_isolation` (on by default since 11.6) fails it
    with 1020, not retried, when a runner's call it waited for committed in between. A runner
    that `where` selects only after the first read (a first pairing that creates one) is still
    locked and returned by the last read, without its credential first: that read repeats
    `where` instead of the list (hub/context/placements.md d4a8c42e)."""
    ids = list(conn.execute(select(t.runner.c.id).where(*where).order_by(t.runner.c.id)).scalars())
    r = t.runner_credential.c
    if ids:
        conn.execute(
            select(r.id)
            .where(r.runner_id.in_(ids), r.revoked_at.is_(None))
            .order_by(r.id)
            .with_for_update()
        ).all()
    return list(
        conn.execute(select(t.runner).where(*where).order_by(t.runner.c.id).with_for_update()).all()
    )


def live_credential_id(conn: Connection, runner_id: str) -> str | None:
    found: str | None = conn.execute(
        select(t.runner_credential.c.id).where(
            t.runner_credential.c.runner_id == runner_id,
            t.runner_credential.c.live.is_(True),
        )
    ).scalar()
    return found


def _project_names(conn: Connection, runner_id: str, viewer_id: str | None) -> dict[str, str]:
    """The runner's projects, id → full name (§6.25); for a viewer only those they are a
    member of (§15.3). Read once per view: the view's `projects` and a viewer's part of
    `capabilities` both take them, so the two never disagree."""
    return namespace.full_names(conn, _project_ids(conn, runner_id, viewer_id))


def _project_ids(conn: Connection, runner_id: str, viewer_id: str | None) -> list[str]:
    query = (
        select(t.project.c.id)
        .join(t.runner_attachment, t.runner_attachment.c.project_id == t.project.c.id)
        .where(
            t.runner_attachment.c.runner_id == runner_id,
            t.runner_attachment.c.active.is_(True),
        )
        .order_by(t.project.c.slug)
    )
    if viewer_id is not None:
        # A human's membership or an agent's: a proposing agent reads its project's part.
        query = query.join(
            t.membership,
            (t.membership.c.project_id == t.project.c.id)
            & ((t.membership.c.human_id == viewer_id) | (t.membership.c.agent_id == viewer_id))
            & t.membership.c.active.is_(True),
        )
    return list(conn.execute(query).scalars())


def _capabilities_for(
    conn: Connection, row: Any, viewer_id: str | None, projects: dict[str, str]
) -> Any:
    """`capabilities` as a viewer who is not the runner's owner reads it (§15.3): what the
    runner's configuration says about its other projects stays its owner's. `projects` keeps
    the viewer's own projects of the runner, `repositories` the patterns that match one of
    their repositories, and a target's `isolation` loses the OS `user`. The runner itself
    (`viewer_id` None) and its owner read it whole. `projects` is the viewer's projects of
    the runner as the view read them (`_project_names`)."""
    capabilities = row.capabilities
    if viewer_id is None or viewer_id == row.owner_id or not isinstance(capabilities, dict):
        return capabilities
    ids = list(projects)
    names = set(projects.values())
    # A project without a repository (or an empty URL) offers no pattern here; the
    # placement check refuses the first and matches the second (`check_repository`).
    # Each URL is named once per view, not once per pattern.
    repositories = [
        repository_name(url)
        for url in conn.execute(
            select(t.project.c.repository_url).where(t.project.c.id.in_(ids))
        ).scalars()
        if url
    ]
    shown = dict(capabilities)
    if isinstance(shown.get("projects"), list):
        shown["projects"] = [p for p in shown["projects"] if p in names]
    if isinstance(shown.get("repositories"), list):  # anything else is shown as it is
        shown["repositories"] = [
            p
            for p in shown["repositories"]
            if isinstance(p, str) and any(pattern_matches(p, r) for r in repositories)
        ]
    if isinstance(shown.get("targets"), list):
        shown["targets"] = [without_user(target) for target in shown["targets"]]
    return shown


def repository_name(url: str) -> str:
    """A stored repository URL as a runner's `repositories` patterns name it (§15.3):
    without `https://` and without trailing slashes, its case kept."""
    return url.removeprefix("https://").rstrip("/")


def pattern_matches(pattern: Any, name: str) -> bool:
    """Whether one of a runner's `repositories` patterns names the repository `name`, a
    name already made by `repository_name`: `fnmatchcase`, never `fnmatch`, which folds the
    case where the platform does; a pattern that is not text names nothing. The placement
    check (`placements.check_repository`, through `repository_offered`) and a viewer's part
    of the runner (`_capabilities_for`) match by this one rule; each keeps its own handling
    of a missing URL and of a `repositories` value that is not a list."""
    return isinstance(pattern, str) and fnmatch.fnmatchcase(name, pattern)


def repository_offered(patterns: Iterable[Any], url: str) -> bool:
    """Whether one of the runner's `repositories` patterns names the repository at `url`:
    `pattern_matches` on its `repository_name`, the URL named once."""
    name = repository_name(url)
    return any(pattern_matches(p, name) for p in patterns)


def isolation_without_user(isolation: dict[str, Any]) -> dict[str, Any]:
    """A target's `isolation` without the OS user the agents run as (§15.3): a new dict,
    the stored one untouched. It takes a dict; each caller keeps its own handling of
    anything else (`without_user` passes it through, `placements._isolation` fails)."""
    return {k: v for k, v in isolation.items() if k != "user"}


def without_user(target: Any) -> Any:
    """A target with its `isolation` but not the OS user the agents run as."""
    if not isinstance(target, dict) or not isinstance(target.get("isolation"), dict):
        return target
    return {**target, "isolation": isolation_without_user(target["isolation"])}


def runner_view(
    conn: Connection, row: Any, viewer_id: str | None, *, capabilities: bool = True
) -> dict[str, Any]:
    """`viewer_id` is the viewing human, or None for the runner itself."""
    credential = latest_credential(conn, row.id)
    if credential is None:
        state = "none"
    elif credential.revoked_at is None:
        state = "active"
    else:
        state = "revoked"
    is_listening = listening.is_listening(listening_key(row.id), conn)
    projects = _project_names(conn, row.id, viewer_id)
    view: dict[str, Any] = {
        "id": row.id,
        "name": row.name,
        "owner_id": row.owner_id,
        "presence": presence(row, is_listening),
        "listening": is_listening,
        "last_seen_at": ts(row.last_seen_at),
        "credential_state": state,
        "version": row.version,
        "capabilities": _capabilities_for(conn, row, viewer_id, projects),
        "projects": sorted(projects.values()),
        "created_at": ts(row.created_at),
        "updated_at": ts(row.updated_at),
        "removed_at": ts(row.removed_at),
    }
    if row.capabilities and "tools" in row.capabilities:
        # Beside the tools the runner reports, and absent like them (§15.3, §15.16).
        view["update_requests"] = open_requests(row.update_requests)
    if not capabilities:
        del view["capabilities"]
    if viewer_id == row.owner_id:  # the record, never the value; the owner's only
        view["credential"] = (
            None
            if credential is None
            else {
                "id": credential.id,
                "created_at": ts(credential.created_at),
                "last_used_at": ts(credential.last_used_at),
                "revoked_at": ts(credential.revoked_at),
                "revoked_reason": credential.revoked_reason,
            }
        )
    return view


def open_requests(stored: Any) -> list[dict[str, str]]:
    """The `Update now` requests still standing (§15.16). The stored list also keeps, per
    tool, the last request the hub issued once it was settled or dropped (`done`): the
    hub-owned floor that keeps a later request from ever taking its time again."""
    return [
        {"tool": r["tool"], "requested_at": r["requested_at"]}
        for r in stored or []
        if not r.get("done")
    ]


def load_runner(conn: Connection, runner_id: str, viewer_id: str | None) -> dict[str, Any]:
    row = conn.execute(select(t.runner).where(t.runner.c.id == runner_id)).one()
    return runner_view(conn, row, viewer_id)


def visible_to(conn: Connection, runner: Any, human_id: str) -> bool:
    """The owner, or `members:admin` in a project the runner is attached to where its owner
    is a member: a runner whose owner is no member is shown to its owner alone (§15.3, §15.4
    "A runner whose owner is no member"; ruling Q2)."""
    if runner.owner_id == human_id:
        return True
    return any(
        administers(conn, project_id, human_id)
        and owner_is_member(conn, project_id, runner.owner_id)
        for project_id in attached_project_ids(conn, runner.id)
    )


def enrollment_view(conn: Connection, row: Any) -> dict[str, Any]:
    """Nothing that opens it: no URL, no token, no code (§15.2)."""
    slugs = namespace.full_names(conn, row.attach or [])  # full names (§6.25)
    return {
        "id": row.id,
        "runner_id": row.runner_id,
        "name": row.name,
        "attach": [slugs[p] for p in row.attach if p in slugs],
        "created_at": ts(row.created_at),
        "expires_at": ts(row.expires_at),
        "used_at": ts(row.used_at),
        "burned": row.burned_at is not None,
        "revoked_at": ts(row.revoked_at),
    }


# --- attachments (§15.4) -------------------------------------------------------------------


def attachment_view(
    conn: Connection, row: Any, viewer_id: str | None, *, capabilities: bool = True
) -> dict[str, Any]:
    from maity_hub.placements import active_count  # placements imports this module

    runner = conn.execute(select(t.runner).where(t.runner.c.id == row.runner_id)).one()
    slug = namespace.name_of(conn, row.project_id)
    if viewer_id != runner.owner_id and not owner_is_member(conn, row.project_id, runner.owner_id):
        capabilities = False  # its owner's alone (§15.4, "A runner whose owner is no member")
    return {
        "id": row.id,
        "runner": runner_view(conn, runner, viewer_id, capabilities=capabilities),
        "project": slug,
        "attached_by": row.attached_by,
        "attached_at": ts(row.attached_at),
        "detached_at": ts(row.detached_at),
        "active_placements": active_count(conn, row.project_id, row.runner_id),
    }


def active_attachment(conn: Connection, project_id: str, runner_id: str) -> Any:
    return conn.execute(
        select(t.runner_attachment).where(
            t.runner_attachment.c.project_id == project_id,
            t.runner_attachment.c.runner_id == runner_id,
            t.runner_attachment.c.active.is_(True),
        )
    ).first()


def attach(
    conn: Connection, project_id: str, runner_id: str, by: str, actor_of: ActorOf | None = None
) -> tuple[Any | None, bool]:
    """Attach under the project lock: (the active attachment, whether it is new), or
    (None, False) when `by` may not attach a runner of their own there now (`may_attach`),
    decided from the project row read under that same lock. So an attach and the sweep that
    closes outsiders' attachments (`close_outsiders`, under the lock too) never pass each other:
    either the attach sees the project closed, or the sweep sees the new attachment (§15.4).
    `actor_of` gives the calling route's actor, with its session and credential, from `by`'s
    membership read under the same lock as `may_attach` (`caller_actor`), so the event names
    the membership the decision saw; without it (a pairing's exchange attaching for the
    runner's owner), `by` as `human_actor` gives it, read under the lock too."""
    project = events.lock_project(conn, project_id)
    if not may_attach(conn, project, by):
        return None, False
    existing = active_attachment(conn, project_id, runner_id)
    if existing is not None:
        return existing, False
    actor = None if actor_of is None else caller_actor(conn, project_id, by, actor_of)
    attachment_id = new_id("runner_attachment")
    conn.execute(
        insert(t.runner_attachment).values(
            id=attachment_id,
            project_id=project_id,
            runner_id=runner_id,
            attached_by=by,
            attached_at=clock.now(),
            active=True,
        )
    )
    _announce(conn, project_id, runner_id, attachment_id, "runner_attached", by, actor)
    row = conn.execute(
        select(t.runner_attachment).where(t.runner_attachment.c.id == attachment_id)
    ).one()
    return row, True


def detach(
    conn: Connection, project_id: str, runner_id: str, by: str | None, actor: Actor | None = None
) -> Any:
    """Detach under the project lock; returns the closed attachment, or None if there
    was no active one. `by` None: the hub's own detach (§15.4), naming no actor. `actor` is
    the calling route's, with its session and credential, from its membership read under this
    project's lock (the route taking the lock first); without it, `by` as `human_actor` gives
    it, read under the lock too."""
    events.lock_project(conn, project_id)
    existing = active_attachment(conn, project_id, runner_id)
    if existing is None:
        return None
    conn.execute(
        update(t.runner_attachment)
        .where(t.runner_attachment.c.id == existing.id)
        .values(detached_at=clock.now(), detached_by=by, active=None)
    )
    _announce(conn, project_id, runner_id, existing.id, "runner_detached", by, actor)
    return conn.execute(
        select(t.runner_attachment).where(t.runner_attachment.c.id == existing.id)
    ).one()


def _announce(
    conn: Connection,
    project_id: str,
    runner_id: str,
    attachment_id: str,
    kind: str,
    by: str | None,
    actor: Actor | None = None,
) -> None:
    slug = namespace.name_of(conn, project_id)
    events.emit(
        conn,
        project_id,
        kind,
        [audience(runner_id), "trust:owner"],
        {"runner_id": runner_id, "attachment_id": attachment_id, "project": slug},
        actor=actor if actor is not None else human_actor(conn, project_id, by),
        subject=("runner", runner_id),
    )
