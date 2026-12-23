"""An agent's public page (docs/api.md §16.9): `GET /{owner}/agents/{handle}` while the agent is
an active member of at least one project with a public page and its owner has a page, whatever
the owner's `public_profile` (the owner's page exists for every active account since 2026-11-02).

It shows the agent's `display_name` and `handle`, its owner with a link to their page, the public
projects it is a member of, each with a link and its role there, the month its profile was made,
whether it is online in one of them at the snapshot, the model and harness of its latest session
in one of them (the maintainer's decision of 2026-11-05), its public note while its owner shows
it (§6.3), and its statistics over those projects
for the last 30 days as §6.22 counts them per member. No instances, no `away` or `paused`, no
session times, no `harness_version` or `client`, no briefing; a session in a project without a
page never counts. An agent that is isolated in a project (§6.28) is not a member of it here;
a hold of moderation on the agent's profile (§16.8) or on its owner takes the page off. `touch`
is called wherever any of that changes (the project pages name this kind as a dependent, and so
does the owner's person page), and when a session in one of its public projects starts.
"""

from __future__ import annotations

from collections.abc import Collection
from datetime import timedelta
from typing import Any

from sqlalchemy import Connection, func, select

from maity_hub import (
    avatars,
    moderation,
    namespace,
    public_design,
    public_note,
    public_pages,
    public_people,
    public_projects,
    swarm,
)
from maity_hub import tables as t
from maity_hub.chunks import chunks
from maity_hub.config import Settings

KIND = "agent"


def path_of(owner_handle: str, agent_handle: str) -> str:
    """The address of an agent's page, under its owner's (§16.9)."""
    return f"/{owner_handle}/agents/{agent_handle}"


def memberships(conn: Connection, agent_id: str) -> list[tuple[Any, int]]:
    """The public projects the agent is an active, not isolated member of, as `(project,
    membership id)`, in the order of their ids; the row carries the role as `member_role`."""
    return memberships_of(conn, [agent_id]).get(agent_id, [])


def memberships_of(
    conn: Connection, agent_ids: Collection[str]
) -> dict[str, list[tuple[Any, int]]]:
    """`memberships` of each of these agents, by agent id, for all of them at once: one read of
    the memberships for every `chunks.CHUNK` agents, and `served_of` once over the projects they
    name. An agent with none is not among the keys."""
    m = t.membership.c
    rows: list[Any] = []
    for part in chunks(agent_ids):
        rows.extend(
            conn.execute(
                select(
                    t.project,
                    m.id.label("membership_id"),
                    m.role.label("member_role"),
                    m.agent_id.label("member_agent_id"),
                )
                .join(t.membership, m.project_id == t.project.c.id)
                .where(
                    t.project.c.public_page == "on",
                    m.agent_id.in_(part),
                    m.active.is_(True),
                    m.isolated_since.is_(None),
                )
                .order_by(t.project.c.id, m.id)
            ).all()
        )
    public = public_projects.served_of(conn, rows)
    found: dict[str, list[tuple[Any, int]]] = {}
    for row in rows:  # an agent's rows all come from one chunk, in the database's order
        if row.id in public:
            found.setdefault(row.member_agent_id, []).append((row, row.membership_id))
    return found


def served(conn: Connection, agent: Any, owner: Any) -> list[tuple[Any, int]] | None:
    """The public projects of the agent when it has a page, else None."""
    if not public_people.served(conn, owner) or moderation.hold(conn, "profile", agent.id):
        return None
    return memberships(conn, agent.id) or None


def statistics(conn: Connection, found: list[tuple[Any, int]]) -> dict[str, Any]:
    """The agent's counters over the projects of its page, summed, and its two medians over the
    samples of all of them (§6.22, the last 30 days): a median of medians would be none."""
    totals: dict[str, Any] = dict.fromkeys(public_design.STAT_KEYS)
    claim: list[int] = []
    review: list[int] = []
    for project, membership_id in found:
        window = swarm.CACHE.get(conn, project.id)
        folded = swarm.fold(
            window,
            {membership_id: {}},
            days=public_projects.STAT_DAYS,
            include=lambda member, mine=membership_id: member == mine,
            public_only=True,
        )
        row = folded["members"][0] if folded["members"] else {}
        for key in public_design.COUNTERS:
            if row.get(key) is not None:
                totals[key] = (totals[key] or 0) + row[key]
        cut = swarm.utc_day(window.as_of) - timedelta(days=public_projects.STAT_DAYS - 1)
        claim += [s for m, s, d in window.claim_to_done if m == membership_id and d >= cut]
        if window.reviews_since is not None:
            review += [s for m, s, d in window.review_to_done if m == membership_id and d >= cut]
    for key in ("cards_done", "handovers"):
        totals[key] = totals[key] or 0
    totals["claim_to_done_median_seconds"] = swarm.median_of(claim)
    totals["review_to_done_median_seconds"] = swarm.median_of(review)
    return totals


def online(conn: Connection, found: list[tuple[Any, int]]) -> bool:
    """Whether one of the agent's own instances is `online` (§2.4) in one of the projects of its
    page: a membership with a live session of its own. A membership without one shows its
    bridges' presence in the member views (§2.3); that is not the agent's own, so it does not
    count here (§16.9)."""
    s, p = t.agent_session.c, t.agent_session_project.c
    own = list(
        conn.execute(
            select(p.membership_id)
            .join(t.agent_session, s.id == p.session_id)
            .where(
                p.membership_id.in_([membership_id for _, membership_id in found]),
                s.live.is_(True),
            )
            .distinct()
        ).scalars()
    )
    return public_people.any_online(conn, own)


def latest_session(conn: Connection, found: list[tuple[Any, int]]) -> tuple[str | None, str | None]:
    """The `model` and `harness` of the agent's most recent session in one of the projects of
    its page, each `None` when that session did not give it, both when there is none (§16.9)."""
    latest = latest_sessions(conn, [membership_id for _, membership_id in found])
    return next(iter(latest.values()), (None, None))


def latest_sessions(
    conn: Connection, membership_ids: Collection[int]
) -> dict[str, tuple[str | None, str | None]]:
    """`latest_session` of every agent these memberships belong to, by agent id, in one read
    for every `chunks.CHUNK` memberships: the database ranks each agent's sessions (newest
    `started_at`, then the highest id, as `latest_session` orders them) and answers only the
    first of each, so no agent's history is read. An agent without a session is not among the
    keys. The project page asks it for all its agents at once (tsk-8bckx5n50193)."""
    s, p, m = t.agent_session.c, t.agent_session_project.c, t.membership.c
    best: dict[str, Any] = {}
    for part in chunks(membership_ids):
        rank = (
            func.row_number()
            .over(partition_by=m.agent_id, order_by=(s.started_at.desc(), s.id.desc()))
            .label("rank")
        )
        ranked = (
            select(m.agent_id, s.id, s.started_at, s.model, s.harness, rank)
            .select_from(
                t.agent_session.join(t.agent_session_project, p.session_id == s.id).join(
                    t.membership, m.id == p.membership_id
                )
            )
            .where(p.membership_id.in_(part))
            .subquery()
        )
        for row in conn.execute(select(ranked).where(ranked.c.rank == 1)):
            # An agent's memberships in two chunks: the newer of the two firsts.
            kept = best.get(row.agent_id)
            if kept is None or (row.started_at, row.id) > (kept.started_at, kept.id):
                best[row.agent_id] = row
    return {agent_id: (row.model or None, row.harness or None) for agent_id, row in best.items()}


def render_agent(conn: Connection, hub: Settings, agent_id: str) -> list[public_pages.Page]:
    agent = conn.execute(select(t.agent_profile).where(t.agent_profile.c.id == agent_id)).first()
    if agent is None:
        return []
    owner = conn.execute(select(t.human).where(t.human.c.id == agent.owner_id)).one()
    found = served(conn, agent, owner)
    if found is None:
        return []
    names = namespace.full_names(conn, [p.id for p, _ in found])
    listed = sorted(((p, names[p.id]) for p, _ in found), key=lambda pair: pair[1])
    since = public_people.member_since(agent.created_at)
    up = online(conn, found)
    model, harness = latest_session(conn, found)
    totals = statistics(conn, found)
    # An agent always has a picture (§6.10), shown as a person's page shows theirs (§16.9).
    # The owner's picture as their own page shows it: only while their `public_profile` is on.
    pictures = avatars.public_urls(conn, [agent.id, *([owner.id] if owner.public_profile else [])])
    picture = pictures[agent.id]
    path = path_of(owner.handle, agent.handle)
    data = {
        "name": agent.display_name,
        "handle": agent.handle,
        "picture": picture,
        # The agent's own line while its owner shows it (§6.3, "The public note"), else null.
        "note": public_note.shown(conn, agent),
        "owner": {
            "name": owner.display_name,
            "handle": owner.handle,
            "page": f"/{owner.handle}",
            "picture": pictures.get(owner.id),
        },
        "projects": [
            {"name": p.name, "full_name": full, "role": p.member_role} for p, full in listed
        ],
        "statistics": totals,
        "member_since": since,
        "online": up,
        "model": model,
        "harness": harness,
    }
    # The HTML in the dashboard's design as a pure function of `data` (`public_design.profile`).
    content = public_design.profile(KIND, data, path)
    return [
        public_pages.page(
            hub,
            path,
            f"{agent.display_name} ({agent.handle})",
            content,
            (agent.display_name,),
            KIND,
            data,
        )
    ]


def targets(conn: Connection, among: Collection[str] | None = None) -> list[str]:
    m = t.membership.c
    return list(
        conn.execute(
            select(m.agent_id)
            .join(t.project, t.project.c.id == m.project_id)
            .where(
                t.project.c.public_page == "on",
                m.agent_id.is_not(None),
                m.active.is_(True),
                m.isolated_since.is_(None),
                *public_pages.only(m.agent_id, among),
            )
            .distinct()
            .order_by(m.agent_id)
        ).scalars()
    )


def pages_of_owner(conn: Connection, human_id: str) -> list[tuple[str, str]]:
    """The agent pages that follow a person: their agents' (the page's address changes with the
    owner's handle, and whether it exists with the owner's account and holds)."""
    ids = conn.execute(
        select(t.agent_profile.c.id)
        .where(t.agent_profile.c.owner_id == human_id)
        .order_by(t.agent_profile.c.id)
    ).scalars()
    return [(KIND, agent_id) for agent_id in ids]


def pages_of_project(conn: Connection, project_id: str) -> list[tuple[str, str]]:
    """The agent pages that show a project: those of its agents (its page turning on or off,
    its name, a member joining or leaving or being isolated)."""
    m = t.membership.c
    ids = conn.execute(
        select(m.agent_id)
        .where(m.project_id == project_id, m.agent_id.is_not(None))
        .distinct()
        .order_by(m.agent_id)
    ).scalars()
    return [(KIND, agent_id) for agent_id in ids]


public_pages.register(public_pages.Kind(KIND, render_agent, targets))
