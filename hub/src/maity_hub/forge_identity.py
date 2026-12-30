"""Who acts with which forge write credential (docs/api.md §11.8): an agent profile's
assignments, an owner's defaults, the resolution and `forge_identity`, and the event that
tells a project an agent's identity changed.

The resolution is read, never stored (§11.8, "Resolution"): for an agent A in project X whose
repository is on host H, the first of A's assignment for X on H, A's assignment for every
project on H, and A's owner's default for X, A's role there and H decides, an entry whose
credential's `repositories` does not admit X's repository counting as none. An entry that
counts decides whatever its credential's status: a `rejected` or `expired` one gives no write
access and is never replaced by a later step, so an agent's identity changes only when its
owner changes something.

The store of the credentials themselves is `maity_hub.forge_credentials`; this module reads
it and adds the two tables that name a credential, `forge_assignment` and `forge_default`.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, delete, insert, select

from maity_hub import clock, events, forge, forge_credentials, gitlab, namespace, project_roles
from maity_hub import tables as t
from maity_hub.errors import ApiError, invalid
from maity_hub.notifications import records

# The limits of §1.7.
ASSIGNMENTS_MAX = 20
DEFAULTS_MAX = 200
EVENT = "forge_identity_changed"  # §8.2
# `source` of each step of the resolution (§11.8).
AGENT, ALL_PROJECTS, DEFAULT, NONE = "agent", "all_projects", "default", "none"

# The operator's read list (`MAITY_FORGE_HOSTS`, §16.14) the resolution reads a GitLab host
# from: set by `create_app` from the settings, as every reader of a member view needs it and
# none of them carries the settings. The configuration's own default until then.
_hosts: tuple[tuple[str, str], ...] = (("gitlab.com", "gitlab"),)


def configure(hosts: tuple[tuple[str, str], ...]) -> None:
    global _hosts
    _hosts = tuple(hosts)


def hosts() -> tuple[tuple[str, str], ...]:
    return _hosts


def not_yours() -> ApiError:
    """A credential the caller does not hold, another human's or a deleted one (§11.8)."""
    return ApiError(
        403, "forbidden", "only a credential of your own is assigned", {"reason": "not_yours"}
    )


# --- where a project's repository is ---------------------------------------------------------


@dataclass(frozen=True)
class Place:
    """A project's repository as the resolution reads it: `forge` and `host` where the host is
    github.com or a GitLab host the operator lists, else both None; `url` as stored."""

    forge: str | None
    host: str | None
    url: str | None


def place_of(repository_url: str | None, listed: Iterable[tuple[str, str]] | None = None) -> Place:
    if not repository_url:
        return Place(None, None, None)
    try:
        url = forge.stored_repository_url(repository_url)
    except forge.RepositoryURLError:
        url = repository_url  # a row stored before URLs were normalised keeps its spelling
    host = url.split("://", 1)[-1].split("/", 1)[0].lower()
    if host == forge_credentials.GITHUB_HOST:
        return Place(forge_credentials.GITHUB, host, url)
    if gitlab.listed(host, _hosts if listed is None else listed):
        return Place(forge_credentials.GITLAB, host, url)
    return Place(None, None, url)


def admits(credential: Any, place: Place, repository_url: str | None) -> bool:
    """Whether the credential's `repositories` admit the project's repository: every one for
    null, else the URL on the list as a confirmation compares it (§11.4): as stored, or as the
    project carries it."""
    listed = credential.repositories
    if listed is None:
        return True
    return place.url in listed or (repository_url or "").rstrip("/") in listed


# --- the resolution --------------------------------------------------------------------------


@dataclass(frozen=True)
class Resolved:
    """What one agent membership resolves to: the credential's row that decides, or None."""

    credential: Any | None
    forge: str | None
    host: str | None
    source: str

    def identity(self, now: datetime, *, with_id: bool = True) -> dict[str, Any]:
        """`forge_identity` (§11.8): with the credential's id for the agent itself, without it
        for an admin's member view and the event."""
        row = self.credential
        if row is None:
            named = None
        elif with_id:
            named = {"id": row.id, "name": row.name}
        else:
            named = {"name": row.name}
        return {
            "credential": named,
            "forge": self.forge,
            "host": self.host,
            "login": row.login if row is not None else None,
            "status": (
                forge_credentials.status_at(row.status, row.expires_at, now)
                if row is not None
                else None
            ),
            "source": self.source,
        }

    def login(self, now: datetime) -> str | None:
        """`forge_login`: the login of an `active` resolved credential, else None."""
        shown = self.identity(now)
        return shown["login"] if shown["status"] == "active" else None

    def key(self, now: datetime, *, stored: bool = False) -> tuple[Any, ...]:
        """What a change of the identity is judged by (§11.8, "Records and events"); with
        `stored`, the credential's status as stored rather than as it reads at `now`."""
        shown = self.identity(now)
        row = self.credential
        return (
            row.id if row is not None else None,
            self.source,
            self.forge,
            self.host,
            shown["login"],
            row.status if stored and row is not None else shown["status"],
        )


def resolve_rows(
    conn: Connection, rows: Sequence[Any], listed: Iterable[tuple[str, str]] | None = None
) -> dict[int, Resolved]:
    """Per agent membership row its resolution (§11.8), in a fixed number of reads; a human's
    row has none."""
    agent_rows = [r for r in rows if r.agent_id is not None]
    if not agent_rows:
        return {}
    agent_ids = {r.agent_id for r in agent_rows}
    owners = {
        a.id: a.owner_id
        for a in conn.execute(
            select(t.agent_profile.c.id, t.agent_profile.c.owner_id).where(
                t.agent_profile.c.id.in_(agent_ids)
            )
        )
    }
    project_ids = {r.project_id for r in agent_rows}
    repositories = {
        p.id: p.repository_url
        for p in conn.execute(
            select(t.project.c.id, t.project.c.repository_url).where(
                t.project.c.id.in_(project_ids)
            )
        )
    }
    a = t.forge_assignment.c
    assigned = conn.execute(
        select(t.forge_assignment).where(a.agent_id.in_(agent_ids)).order_by(a.id)
    ).all()
    d = t.forge_default.c
    defaults = conn.execute(
        select(t.forge_default)
        .where(d.human_id.in_(set(owners.values())), d.project_id.in_(project_ids))
        .order_by(d.id)
    ).all()
    wanted = {r.credential_id for r in assigned} | {r.credential_id for r in defaults}
    credentials = (
        {
            c.id: c
            for c in conn.execute(
                select(t.forge_credential).where(t.forge_credential.c.id.in_(wanted))
            )
        }
        if wanted
        else {}
    )
    found: dict[int, Resolved] = {}
    for row in agent_rows:
        url = repositories.get(row.project_id)
        place = place_of(url, listed)
        if place.host is None:
            found[row.id] = Resolved(None, None, None, NONE)
            continue

        def deciding(entries: Iterable[Any], place: Place = place, url: str | None = url) -> Any:
            for entry in entries:
                credential = credentials.get(entry.credential_id)
                if (
                    credential is not None
                    and credential.host == place.host
                    and admits(credential, place, url)
                ):
                    return credential
            return None

        mine = [e for e in assigned if e.agent_id == row.agent_id]
        steps = (
            (AGENT, [e for e in mine if e.project_id == row.project_id]),
            (ALL_PROJECTS, [e for e in mine if e.project_id is None]),
            (
                DEFAULT,
                [
                    e
                    for e in defaults
                    if e.human_id == owners.get(row.agent_id)
                    and e.project_id == row.project_id
                    and e.role == row.role
                ],
            ),
        )
        resolved = Resolved(None, place.forge, place.host, NONE)
        for source, entries in steps:
            credential = deciding(entries)
            if credential is not None:  # the first that counts decides, whatever its status
                resolved = Resolved(credential, place.forge, place.host, source)
                break
        found[row.id] = resolved
    return found


def own_identity(conn: Connection, row: Any) -> dict[str, Any]:
    """The agent's own `forge_identity` in the membership `row`, with the credential's id
    (§5.1, §5.2, §11.8 "Who sees what")."""
    return resolve_rows(conn, [row])[row.id].identity(clock.now())


def own_identities(conn: Connection, rows: Sequence[Any]) -> dict[int, dict[str, Any]]:
    now = clock.now()
    return {i: r.identity(now) for i, r in resolve_rows(conn, rows).items()}


def member_fields(
    conn: Connection, rows: Sequence[Any], *, admin: bool
) -> dict[int, dict[str, Any]]:
    """The forge keys of each agent member's view (§6.2, §11.8 "Who sees what"): for a reader
    with `members:admin` `forge_identity` without the credential's id, for every other member
    `forge_login` alone. A human member's view carries neither."""
    now = clock.now()
    found: dict[int, dict[str, Any]] = {}
    for membership_id, resolved in resolve_rows(conn, rows).items():
        if admin:
            found[membership_id] = {"forge_identity": resolved.identity(now, with_id=False)}
        else:
            found[membership_id] = {"forge_login": resolved.login(now)}
    return found


# --- what the owner reads --------------------------------------------------------------------


def _names(conn: Connection, project_ids: Iterable[str | None]) -> dict[str, str]:
    wanted = {p for p in project_ids if p is not None}
    return namespace.full_names(conn, wanted) if wanted else {}


def _credentials(conn: Connection, ids: Iterable[str]) -> dict[str, Any]:
    wanted = set(ids)
    if not wanted:
        return {}
    return {
        c.id: c
        for c in conn.execute(select(t.forge_credential).where(t.forge_credential.c.id.in_(wanted)))
    }


def assignment_rows(conn: Connection, agent_id: str) -> list[Any]:
    a = t.forge_assignment.c
    return list(
        conn.execute(select(t.forge_assignment).where(a.agent_id == agent_id).order_by(a.id)).all()
    )


def default_rows(conn: Connection, human_id: str) -> list[Any]:
    d = t.forge_default.c
    return list(
        conn.execute(select(t.forge_default).where(d.human_id == human_id).order_by(d.id)).all()
    )


def agent_view(conn: Connection, agent_id: str) -> dict[str, Any]:
    """`GET /agents/{id}/forge-credentials` (§11.8): the profile's assignments as set, and
    `resolved`, one entry per active membership by the resolution, oldest name first."""
    entries = assignment_rows(conn, agent_id)
    credentials = _credentials(conn, (e.credential_id for e in entries))
    members = conn.execute(
        select(t.membership).where(
            t.membership.c.agent_id == agent_id, t.membership.c.active.is_(True)
        )
    ).all()
    names = _names(conn, [*(e.project_id for e in entries), *(m.project_id for m in members)])
    now = clock.now()
    resolutions = resolve_rows(conn, members)
    resolved = []
    for member in members:
        shown = resolutions[member.id].identity(now)
        resolved.append(
            {
                "project": names[member.project_id],
                "host": shown["host"],
                "credential": shown["credential"],
                "login": shown["login"],
                "status": shown["status"],
                "source": shown["source"],
            }
        )
    resolved.sort(key=lambda entry: entry["project"])
    return {
        "assignments": [
            {
                "credential": {"id": e.credential_id, "name": credentials[e.credential_id].name},
                "project": names[e.project_id] if e.project_id is not None else None,
            }
            for e in entries
        ],
        "resolved": resolved,
    }


def defaults_view(conn: Connection, human_id: str) -> dict[str, Any]:
    """`GET /me/forge/credential-defaults` (§11.8): the owner's defaults as set."""
    entries = default_rows(conn, human_id)
    credentials = _credentials(conn, (e.credential_id for e in entries))
    names = _names(conn, (e.project_id for e in entries))
    return {
        "defaults": [
            {
                "project": names[e.project_id],
                "role": e.role,
                "credential": {"id": e.credential_id, "name": credentials[e.credential_id].name},
                "host": credentials[e.credential_id].host,
            }
            for e in entries
        ]
    }


def uses_of(conn: Connection, human_id: str) -> dict[str, dict[str, list[dict[str, Any]]]]:
    """Per credential of the owner, its `assignments` and `defaults` as its own answer shows
    them (§11.8, "The credential")."""
    owned = select(t.forge_credential.c.id).where(t.forge_credential.c.human_id == human_id)
    a = t.forge_assignment.c
    assigned = conn.execute(
        select(t.forge_assignment, t.agent_profile.c.handle)
        .join(t.agent_profile, t.agent_profile.c.id == a.agent_id)
        .where(a.credential_id.in_(owned))
        .order_by(a.id)
    ).all()
    defaults = default_rows(conn, human_id)
    names = _names(conn, [*(e.project_id for e in assigned), *(e.project_id for e in defaults)])
    uses: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for e in assigned:
        uses.setdefault(e.credential_id, {"assignments": [], "defaults": []})["assignments"].append(
            {
                "agent": {"id": e.agent_id, "handle": e.handle},
                "project": names[e.project_id] if e.project_id is not None else None,
            }
        )
    for e in defaults:
        uses.setdefault(e.credential_id, {"assignments": [], "defaults": []})["defaults"].append(
            {"project": names[e.project_id], "role": e.role}
        )
    return uses


# --- what the owner writes -------------------------------------------------------------------


@dataclass(frozen=True)
class Entry:
    """One checked entry of a set: the owner's credential, the project's row (None for every
    project, an assignment only) and the role (a default only)."""

    credential: Any
    project: Any | None
    role: str | None = None

    def key(self) -> tuple[str, str | None, str | None]:
        return (
            self.credential.id,
            self.project.id if self.project is not None else None,
            self.role,
        )


def _credential(conn: Connection, owner_id: str, credential_id: Any) -> Any:
    row = (
        forge_credentials.own(conn, owner_id, credential_id)
        if isinstance(credential_id, str)
        else None
    )
    if row is None:
        raise not_yours()
    return row


def checked_assignments(
    conn: Connection,
    owner_id: str,
    entries: Sequence[tuple[str, str | None]],
    read_project: Callable[[str], Any | None],
) -> list[Entry]:
    """The entries of `PUT /agents/{id}/forge-credentials`, checked in order (§11.8): at most
    20; each credential the profile owner's own (`not_yours`); each project a full name the
    caller reads (`read_project`, None where not: `unknown_project`); no two entries for the
    same project, or both for every project, on the same host (`duplicate_host`)."""
    if len(entries) > ASSIGNMENTS_MAX:
        raise invalid({"assignments": "too_many"}, f"at most {ASSIGNMENTS_MAX} assignments")
    checked: list[Entry] = []
    seen: set[tuple[str | None, str]] = set()
    for index, (credential_id, name) in enumerate(entries):
        credential = _credential(conn, owner_id, credential_id)
        project = None
        if name is not None:
            project = read_project(name)
            if project is None:
                raise invalid(
                    {f"assignments.{index}.project": "unknown_project"}, "no project of that name"
                )
        place = (project.id if project is not None else None, credential.host)
        if place in seen:
            raise invalid(
                {f"assignments.{index}": "duplicate_host"},
                "one credential per project and host",
            )
        seen.add(place)
        checked.append(Entry(credential, project))
    return checked


def checked_defaults(
    conn: Connection,
    owner_id: str,
    entries: Sequence[tuple[str, str, str]],
    read_project: Callable[[str], Any | None],
) -> list[Entry]:
    """The entries of `PUT /me/forge/credential-defaults`, checked in order (§11.8): at most
    200; each credential the owner's own; each project a full name the caller reads; each role
    a membership role of that project, built-in or the project's own, compared exactly
    (`unknown_role`); no two entries for the same project, role and host (`duplicate_host`)."""
    if len(entries) > DEFAULTS_MAX:
        raise invalid({"defaults": "too_many"}, f"at most {DEFAULTS_MAX} defaults")
    checked: list[Entry] = []
    seen: set[tuple[str, str, str]] = set()
    for index, (name, role, credential_id) in enumerate(entries):
        credential = _credential(conn, owner_id, credential_id)
        project = read_project(name)
        if project is None:
            raise invalid(
                {f"defaults.{index}.project": "unknown_project"}, "no project of that name"
            )
        if project_roles.base_of(project, role) is None:
            raise invalid({f"defaults.{index}.role": "unknown_role"}, "no role of that name")
        place = (project.id, role, credential.host)
        if place in seen:
            raise invalid(
                {f"defaults.{index}": "duplicate_host"}, "one credential per role and host"
            )
        seen.add(place)
        checked.append(Entry(credential, project, role))
    return checked


def assignments_change(conn: Connection, agent_id: str, entries: Sequence[Entry]) -> bool:
    """Whether the set differs from the stored one: what asks for the step-up (§11.8)."""
    stored = {(e.credential_id, e.project_id, None) for e in assignment_rows(conn, agent_id)}
    return stored != {e.key() for e in entries}


def defaults_change(conn: Connection, human_id: str, entries: Sequence[Entry]) -> bool:
    stored = {(e.credential_id, e.project_id, e.role) for e in default_rows(conn, human_id)}
    return stored != {e.key() for e in entries}


def _record(conn: Connection, owner_id: str, credential: Any, change: str, **about: Any) -> None:
    """The owner's record of an assignment or a default set or removed (§11.8, §18.1)."""
    records.write(
        conn,
        owner_id,
        "forge_access_changed",
        {
            "forge": credential.forge,
            "source": forge_credentials.SOURCE,
            "change": change,
            "credential": {"id": credential.id, "name": credential.name},
            "login": credential.login,
            **about,
        },
    )


def set_assignments(conn: Connection, agent: Any, entries: Sequence[Entry]) -> None:
    """Store the profile's whole set, in the order sent, and record each entry that came or
    went (`assigned`, `unassigned`); a set as stored changes nothing."""
    before = assignment_rows(conn, agent.id)
    old = {(e.credential_id, e.project_id) for e in before}
    new = {(e.credential.id, e.project.id if e.project is not None else None) for e in entries}
    if old == new:
        return
    conn.execute(delete(t.forge_assignment).where(t.forge_assignment.c.agent_id == agent.id))
    now = clock.now()
    for entry in entries:
        conn.execute(
            insert(t.forge_assignment).values(
                agent_id=agent.id,
                credential_id=entry.credential.id,
                project_id=entry.project.id if entry.project is not None else None,
                created_at=now,
            )
        )
    credentials = _credentials(conn, (e.credential_id for e in before))
    names = _names(conn, [*(p for _, p in old), *(p for _, p in new)])
    shown = {"id": agent.id, "handle": agent.handle}
    for credential_id, project_id in sorted(old - new, key=str):
        _record(
            conn,
            agent.owner_id,
            credentials[credential_id],
            "unassigned",
            agent=shown,
            project=names.get(project_id) if project_id is not None else None,
        )
    for entry in entries:
        project_id = entry.project.id if entry.project is not None else None
        if (entry.credential.id, project_id) not in old:
            _record(
                conn,
                agent.owner_id,
                entry.credential,
                "assigned",
                agent=shown,
                project=names.get(project_id) if project_id is not None else None,
            )


def set_defaults(conn: Connection, human_id: str, entries: Sequence[Entry]) -> None:
    """Store the owner's whole set of defaults, in the order sent, and record each entry that
    came or went (`assigned`, `unassigned` with `default: {project, role}`)."""
    before = default_rows(conn, human_id)
    old = {(e.credential_id, e.project_id, e.role) for e in before}
    new = {e.key() for e in entries}
    if old == new:
        return
    conn.execute(delete(t.forge_default).where(t.forge_default.c.human_id == human_id))
    now = clock.now()
    for entry in entries:
        assert entry.project is not None and entry.role is not None
        conn.execute(
            insert(t.forge_default).values(
                human_id=human_id,
                project_id=entry.project.id,
                role=entry.role,
                credential_id=entry.credential.id,
                created_at=now,
            )
        )
    credentials = _credentials(conn, (e.credential_id for e in before))
    names = _names(conn, [*(p for _, p, _ in old), *(p for _, p, _ in new)])
    for credential_id, project_id, role in sorted(old - new, key=str):
        _record(
            conn,
            human_id,
            credentials[credential_id],
            "unassigned",
            default={"project": names[str(project_id)], "role": role},
        )
    for entry in entries:
        if entry.key() not in old:
            assert entry.project is not None
            _record(
                conn,
                human_id,
                entry.credential,
                "assigned",
                default={"project": names[entry.project.id], "role": entry.role},
            )


def forget_credential(conn: Connection, credential_id: str) -> None:
    """A deleted credential's assignments and defaults go with it (§11.8): its own
    `credential_deleted` record says so, none is written for each."""
    conn.execute(
        delete(t.forge_assignment).where(t.forge_assignment.c.credential_id == credential_id)
    )
    conn.execute(delete(t.forge_default).where(t.forge_default.c.credential_id == credential_id))


def forget_agent(conn: Connection, agent_id: str) -> None:
    """A deleted profile's assignments go with it (§6.3, §11.8)."""
    conn.execute(delete(t.forge_assignment).where(t.forge_assignment.c.agent_id == agent_id))


def forget_human(conn: Connection, human_id: str) -> None:
    """An account's deletion (§2.9): the assignments of its credentials and of its agents,
    and its defaults, before its credentials go."""
    owned = select(t.forge_credential.c.id).where(t.forge_credential.c.human_id == human_id)
    agents = select(t.agent_profile.c.id).where(t.agent_profile.c.owner_id == human_id)
    a = t.forge_assignment.c
    conn.execute(delete(t.forge_assignment).where(a.credential_id.in_(owned)))
    conn.execute(delete(t.forge_assignment).where(a.agent_id.in_(agents)))
    conn.execute(delete(t.forge_default).where(t.forge_default.c.human_id == human_id))


# --- the event -------------------------------------------------------------------------------


@dataclass(frozen=True)
class Snapshot:
    """The resolution of every active membership of an owner's agents before a write."""

    rows: dict[int, Any]
    keys: dict[int, tuple[Any, ...]]


def _owned_members(conn: Connection, owner_id: str) -> list[Any]:
    return list(
        conn.execute(
            select(t.membership)
            .join(t.agent_profile, t.agent_profile.c.id == t.membership.c.agent_id)
            .where(t.agent_profile.c.owner_id == owner_id, t.membership.c.active.is_(True))
            .order_by(t.membership.c.id)
        ).all()
    )


def snapshot(conn: Connection, owner_id: str, *, stored: bool = False) -> Snapshot:
    """Before a write that can change which credential the owner's agents act with. With
    `stored`, each credential's status as stored, not as it reads now, for `emit_changes`
    with `stored` too: the daily check that stores a passed expiry as `expired`, and a token's
    replacement that may, compare with the `active` they replace, since nothing emitted the
    event when the expiry passed (§11.8, "Records and events")."""
    rows = _owned_members(conn, owner_id)
    now = clock.now()
    return Snapshot(
        {r.id: r for r in rows},
        {i: r.key(now, stored=stored) for i, r in resolve_rows(conn, rows).items()},
    )


def emit_changes(
    conn: Connection,
    owner_id: str,
    before: Snapshot,
    actor_in: Callable[[str], events.Actor | None],
    *,
    stored: bool = False,
) -> None:
    """`forge_identity_changed` (§8.2) in each project where an agent member's resolved
    identity differs from `before`: another credential or `source`, a new `login`, a
    `status` that changed (with `stored`, as stored, as `before` was taken). To the agent
    member, the admins and the owners; wakes nobody; the credential's `id` left out, never a
    memo or a token."""
    rows = [r for r in _owned_members(conn, owner_id) if r.id in before.keys]
    now = clock.now()
    after = resolve_rows(conn, rows)
    changed = [r for r in rows if after[r.id].key(now, stored=stored) != before.keys[r.id]]
    if not changed:
        return
    events.lock_projects(conn, (r.project_id for r in changed))
    for row in changed:
        events.emit(
            conn,
            row.project_id,
            EVENT,
            [f"member:{row.agent_id}", "trust:admin", "trust:owner"],
            {"member": row.agent_id, "forge_identity": after[row.id].identity(now, with_id=False)},
            actor=actor_in(row.project_id),
            subject=("member", row.agent_id),
        )
