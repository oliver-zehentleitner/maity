"""A project's public page (docs/api.md §16.9): `GET /{owner}/{slug}` while the project's
`public_page` is `on`.

It shows the project's `name` and `full_name`, its state and the `public_about` text, its
people and agents, the repository and its links, the statistics, and a snapshot of what is
happening (Recently, who is online); its views are `public_project_views`. A page is not
served for an archived project, for one a moderation hold stands on, or while its namespace
owner is suspended, waiting for approval or deleted, or an organisation that is suspended or
deleted. Whatever changes one of these calls `public_pages.touch` in its transaction.
"""

from __future__ import annotations

from collections.abc import Collection
from html import escape
from typing import Any

from sqlalchemy import Connection, select

from maity_hub import (
    clock,
    forge,
    landing,
    moderation,
    namespace,
    project_links,
    public_design,
    public_pages,
    public_people,
    render,
    swarm,
)
from maity_hub import tables as t
from maity_hub.chunks import chunks
from maity_hub.config import Settings
from maity_hub.errors import invalid
from maity_hub.frame import FrameInputs

KIND = "project"
VIEWS = "project_views"  # the kind of its Board, Team, Organisation and Why pages
ABOUT_MAX_BYTES = 4096  # 4 KiB (§16.9)


def about_problem(value: str) -> str | None:
    """Why a `public_about` may not be stored: `too_long`, `control_character`, or the `line N`
    of the first line the landing page's Markdown rules (§16.7) refuse; None when it is fine."""
    if landing.CONTROL.search(value):  # before the size: a lone surrogate does not encode
        return "control_character"
    if len(value.encode()) > ABOUT_MAX_BYTES:
        return "too_long"
    return landing.markdown_problem(value)


def check_about(value: str | None) -> str | None:
    """The text to store, or `invalid` (`details.fields.public_about`); empty is none."""
    if not value:
        return None
    problem = about_problem(value)
    if problem is not None:
        raise invalid({"public_about": problem})
    return value


# Each question below asks in IN lists of at most `chunks.CHUNK` ids: `/explore` and the
# landing page's count judge every project with a page on the instance, which no quota bounds.


def served_of(conn: Connection, rows: Collection[Any]) -> set[str]:
    """The ids of `rows` that have a page now, each judged by its own `public_page`, `state`
    and owner columns: the one rule of `served`, `served_among` and the public lists, which
    pass the rows they read. The page is on, the project is not archived and under no
    moderation hold, and its namespace owner is an organisation that is not deleted and under
    no hold, or a human who is active, not deleted and not suspended. At most four statements
    for every `chunks.CHUNK` rows, none when no row has its page on."""
    return standing_of(
        conn, [row for row in rows if row.public_page == "on" and row.state != "archived"]
    )


def standing_of(conn: Connection, rows: Collection[Any]) -> set[str]:
    """The ids of `rows` whose project and namespace owner may show anything in public, the
    part of `served_of` that is not the page's own columns: the project under no moderation
    hold, and its owner an organisation that is not deleted and under no hold, or a human who
    is active, not deleted and not suspended. The badge asks it too (§6.20), which is served
    without a page. At most four statements for every `chunks.CHUNK` rows, none for none."""
    rows = list(rows)
    if not rows:
        return set()
    held: set[str] = set()
    for ids in chunks(row.id for row in rows):
        held.update(moderation.holds_of(conn, "project", ids))
    rows = [row for row in rows if row.id not in held]
    if not rows:
        return set()
    org_ids = {row.owner_org_id for row in rows if row.owner_org_id is not None}
    human_ids = {row.owner_human_id for row in rows if row.owner_org_id is None}
    orgs: set[str] = set()
    for ids in chunks(org_ids):
        found = set(
            conn.execute(
                select(t.org.c.id).where(t.org.c.id.in_(ids), t.org.c.deleted_at.is_(None))
            ).scalars()
        )
        orgs |= found - set(moderation.holds_of(conn, "org", sorted(found)))
    humans: set[str] = set()
    h = t.human.c
    for ids in chunks(human_ids):
        humans.update(
            conn.execute(
                select(h.id).where(
                    h.id.in_(ids),
                    h.account_status == "active",
                    h.deleted_at.is_(None),
                    h.suspended_at.is_(None),
                )
            ).scalars()
        )
    return {
        row.id
        for row in rows
        if (
            row.owner_org_id in orgs
            if row.owner_org_id is not None
            else row.owner_human_id in humans
        )
    }


def served(conn: Connection, project: Any) -> bool:
    """Whether the project has a page now. The row given is judged as it is, not read again:
    a PATCH asks this of the project as it will be (`agent_owners.effective` under
    `routes.projects._refuse_outside_roles`), with a `public_page` not yet written."""
    return bool(served_of(conn, [project]))


def served_among(conn: Connection, project_ids: Collection[str]) -> set[str]:
    """Of `project_ids`, those that have a page now: `served` for many projects at once, as
    stored (the starred tabs on every `GET /me`, §5.1). It reads their rows, one statement for
    every `chunks.CHUNK` ids, and judges them by `served_of`. An id that names no project is simply
    not among them."""
    p = t.project.c
    rows: list[Any] = []
    for ids in chunks(project_ids):
        rows.extend(
            conn.execute(
                select(p.id, p.public_page, p.state, p.owner_org_id, p.owner_human_id).where(
                    p.id.in_(ids), p.public_page == "on", p.state != "archived"
                )
            )
        )
    return served_of(conn, rows)


def public_for_outsiders(conn: Connection, project_ids: Collection[str]) -> set[str]:
    """Of `project_ids`, those public for a reader who is no member: `served_among`, and none
    at all while the instance serves no public pages (`MAITY_PUBLIC_PAGES` off, §16.9). Fail
    closed, as ruled for the stars (hub/context/persistence.md c0e833f1). `served`,
    `served_of` and `served_among` themselves do not ask: most of their callers render pages,
    which happens only while pages are served, and the others (`agent_owners.effective`,
    `landing_stats`) keep their own rules."""
    if not public_pages.serving():
        return set()
    return served_among(conn, project_ids)


def team(
    conn: Connection, project_id: str, who: dict[int, Any] | None = None
) -> tuple[list[Any], list[Any]]:
    """Who the page names (§16.9): the shown members of `public_members.members`, humans and
    agents each in handle order. Active memberships only; a person or agent profile under a
    hold of moderation (§16.8), a suspended owner's agent and an isolated agent (§6.28) are
    neither named nor counted. Hidden members (a hold, an account not served) stay in
    `members` unnamed; `team` drops them. `who` is that read, when the caller has it already
    (`render_project`): `team` names exactly its shown members, even when a membership changed
    since (a member removed, an agent isolated), so that who is named comes from one shared
    membership selection. That is all the shared read fixes, not a snapshot of the whole page:
    the profile order (`_in_handle_order`), the roles (`team_details`), the pictures, who is
    online and the statistics are later reads, each at the time it runs. The handle order is
    the database's `ORDER BY handle`, as before `team` was built from `members`: PostgreSQL
    compares by its locale, Python by code point, and the two disagree on a hyphen
    (hub/context/public-pages.md)."""
    from maity_hub import public_members

    if who is None:
        who = public_members.members(conn, project_id)
    shown = [p for p in who.values() if p.shown]
    humans = _in_handle_order(conn, [p for p in shown if p.human], human=True)
    agents = _in_handle_order(conn, [p for p in shown if not p.human], human=False)
    return humans, agents


def _in_handle_order(conn: Connection, persons: list[Any], *, human: bool) -> list[Any]:
    """`persons` in the order the database gives their handles (`ORDER BY handle`, the order
    `team` had before it was built from `members`), so that no stored page and no page digest
    changes. The order is read for these principals only, not for the project's memberships
    again: who is named is decided by `persons` alone, and a membership that changed since
    they were read can neither drop one nor fail the read. Every one of `persons` comes back
    exactly once, the persons of one principal together in their order in `persons`. Those
    whose profile row is gone meanwhile have no handle to order by and follow the others,
    grouped by principal: the principals in the order each first appears in `persons`, each
    group's persons in their order there, not the whole of `persons` in its order (missing
    principals A and B, `persons` A1, B1, A2: A1, A2, B1)."""
    if not persons:
        return []
    table = t.human if human else t.agent_profile
    of: dict[str, list[Any]] = {}
    for p in persons:
        of.setdefault(p.principal, []).append(p)
    ordered = conn.execute(
        select(table.c.id).where(table.c.id.in_(list(of))).order_by(table.c.handle)
    ).scalars()
    found: list[Any] = []
    for principal in ordered:
        found.extend(of.pop(principal, []))
    for rest in of.values():
        found.extend(rest)
    return found


def member_pictures(
    conn: Connection, humans: list[tuple[str, bool]], agents: list[str]
) -> dict[str, str | None]:
    """The picture of each member as their own page shows it (§16.9), by human or agent id:
    a person's (`humans`, each with their `public_profile`) only while their profile is on,
    `None` otherwise; an agent's always. The one rule of every page whose `data` names members
    with a picture: the project page and its Team and Organisation tabs."""
    from maity_hub import avatars

    pictures: dict[str, str | None] = dict.fromkeys(human_id for human_id, _ in humans)
    pictures |= avatars.public_urls(
        conn, [*(human_id for human_id, shown in humans if shown), *agents]
    )
    return pictures


def team_details(
    conn: Connection, project_id: str, agents: list[Any]
) -> tuple[dict[str, str], dict[str, str | None], set[str]]:
    """What the page's data adds to each one it names besides the picture (§16.9, `project`):
    the role of the membership in this project, as the Team tab shows it, an agent's
    harness, as its own page shows it, and who holds a project's own role that kept the name of
    a built-in role (§2.3 "Marketing"), whose role reads "marketing (custom)". The picture follows
    the member's own page (`member_pictures`, read once by `render_project`)."""
    from maity_hub import public_agents
    from maity_hub.scopes import ROLES

    m = t.membership.c
    roles: dict[str, str] = {}
    custom: set[str] = set()
    for human_id, agent_id, role, base in conn.execute(
        select(m.human_id, m.agent_id, m.role, m.role_base).where(
            m.project_id == project_id, m.active.is_(True)
        )
    ).all():
        roles[human_id or agent_id] = role
        if role in ROLES and base != role:
            custom.add(human_id or agent_id)
    # Each agent's own page's harness, for all of them at once: their public projects in one
    # read and their latest sessions in one more, not six statements per agent on every
    # snapshot (tsk-8bckx5n50193).
    pages = public_agents.memberships_of(conn, [a.principal for a in agents])
    latest = public_agents.latest_sessions(
        conn, [membership_id for found in pages.values() for _, membership_id in found]
    )
    harnesses: dict[str, str | None] = {
        a.principal: latest.get(a.principal, (None, None))[1] if pages.get(a.principal) else None
        for a in agents
    }
    return roles, harnesses, custom


STAT_DAYS = 30


def agent_statistics(
    conn: Connection, project_id: str, named: list[Any] | None = None
) -> dict[str, Any]:
    """The project's statistics reduced for the public (§16.9, §6.22): the last 30 days over
    the agents only, so that no human's contribution appears. `totals` (with
    `cards_done_per_day`) count every agent that is not isolated; `members` has a row, with its
    counters, for each agent the page names (no hold on its profile, an owner not suspended, not
    isolated: `team`). `named` is what `team` found, when the caller has it already."""
    m = t.membership.c
    rows = conn.execute(
        select(m.id, m.agent_id).where(
            m.project_id == project_id,
            m.active.is_(True),
            m.agent_id.is_not(None),
            m.isolated_since.is_(None),  # an isolated agent is not counted
        )
    ).all()
    agents = {row.id for row in rows}
    by_agent = {row.agent_id: row.id for row in rows}
    if named is None:
        _, named = team(conn, project_id)
    people = {
        by_agent[a.principal]: {
            "handle": a.handle,
            "name": a.name,
            "display_name": a.name,
        }
        for a in named
        if a.principal in by_agent
    }
    found = swarm.CACHE.get(conn, project_id)
    folded: dict[str, Any] = swarm.fold(
        found, people, days=STAT_DAYS, include=lambda member: member in agents, public_only=True
    )
    return {"totals": folded["totals"], "members": folded["members"]}


def pages_with_picture(conn: Connection, owner_id: str) -> list[tuple[str, str]]:
    """The project pages that show a member's picture (§16.9, `project`, `team` and
    `organisation`): the page and the views (its Team and Organisation tabs) of each public
    project where the person or the agent is an active member, in its team and in `online`."""
    m = t.membership.c
    ids = conn.execute(
        select(t.project.c.id)
        .join(t.membership, m.project_id == t.project.c.id)
        .where(
            t.project.c.public_page == "on",
            m.active.is_(True),
            (m.human_id == owner_id) | (m.agent_id == owner_id),
        )
        .distinct()
        .order_by(t.project.c.id)
    ).scalars()
    return [(kind, project_id) for project_id in ids for kind in (KIND, VIEWS)]


def _theirs(membership: Any, human_id: str) -> tuple[Any, ...]:
    """The active memberships of a person, as conditions on `membership` (the table or an alias
    of it): their own, and those of the agents whose profile they own."""
    agents = select(t.agent_profile.c.id).where(t.agent_profile.c.owner_id == human_id)
    return (
        membership.c.active.is_(True),
        (membership.c.human_id == human_id) | membership.c.agent_id.in_(agents),
    )


def pages_of_member(conn: Connection, human_id: str) -> list[tuple[str, str]]:
    """The public project pages that show the person: a member, or the owner of an agent that
    is one (a moderation hold on the person's profile, its lifting, a rename or a change of
    what the profile shows changes them, §16.9), and the card pages whose holder, a note's
    author or a note's latest editor is one of those memberships, which name them as the
    Board names a holder: by handle, or "member" while a hold stands."""
    from maity_hub import public_cards

    m = t.membership.c
    ids = conn.execute(
        select(t.project.c.id)
        .join(t.membership, m.project_id == t.project.c.id)
        .where(t.project.c.public_page == "on", *_theirs(t.membership, human_id))
        .distinct()
        .order_by(t.project.c.id)
    ).scalars()
    # Mine first, as the former query did: the active memberships in a project with a page,
    # frozen with their project ids. The editor's projects are those ids, not a second
    # selection that would re-check active, owner or public_page. Holder and author then
    # run as a SELECT of the person's active memberships (any project), re-evaluated in
    # each statement as the former joins were, for cards of a project with a page.
    mine_rows = conn.execute(
        select(m.id, m.project_id)
        .join(t.project, t.project.c.id == m.project_id)
        .where(t.project.c.public_page == "on", *_theirs(t.membership, human_id))
    ).all()
    mine = {row.id for row in mine_rows}
    by_them: set[str] = set()
    for part in chunks(row.project_id for row in mine_rows):
        by_them |= public_cards.edited_by(conn, mine, (t.card.c.project_id.in_(part),))
    public = select(t.project.c.id).where(t.project.c.public_page == "on")
    holding = select(m.id).where(*_theirs(t.membership, human_id))
    cards = sorted(
        public_cards.held_or_noted_by(conn, holding, (t.card.c.project_id.in_(public),)) | by_them
    )
    return [(kind, project_id) for project_id in ids for kind in (KIND, VIEWS)] + [
        (public_cards.KIND, card) for card in cards
    ]


def shown_repository(project: Any) -> str | None:
    """The project's repository URL as its page shows it (§16.9): only while the forge's last
    answer said the repository is public, and only a URL the page may link."""
    url: str | None = project.repository_url if project.repository_public is True else None
    return url if url and landing.safe_target(url) else None


# The forges a project's page names by their own name (§16.9 `repository_platform`); the page
# calls any other "Repository" with no forge's name.
PLATFORMS = ("github", "gitlab")


def repository_platform(
    url: str | None, setting: Any, hosts: Collection[tuple[str, str]]
) -> str | None:
    """`repository_platform` of a project's page (§16.9) for the URL it shows: the kind the
    operator's `MAITY_FORGE_HOSTS` gives its host (a self-hosted GitLab), else the member view's
    `repository.forge` (`forge.link_kind`, the project's `settings.repository_forge` included),
    kept only where it is one of `PLATFORMS`; None for any other forge and for no URL."""
    if url is None:
        return None
    kind = forge.listed_kind(url, hosts) or forge.link_kind(url, setting)
    return kind if kind in PLATFORMS else None


def render_project(conn: Connection, hub: Settings, project_id: str) -> list[public_pages.Page]:
    """The project's page: its `data` first, then the HTML in the dashboard's design as a pure
    function of it (`public_design.page`), so the two cannot show different things."""
    project = conn.execute(select(t.project).where(t.project.c.id == project_id)).first()
    if project is None or not served(conn, project):
        return []
    full = namespace.full_name(conn, project)
    # The project's own links (§6.11): one into the repository's path only while it is public.
    shown_links = project_links.public(
        project.links, project.repository_url, project.repository_public
    )
    from maity_hub import outsiders, public_members, public_snapshot

    # The members are read once for the page: who the Members figure counts and who `team`
    # names come from this one read, and the pictures and who is online take their members
    # from it. Their own rows (avatars, presence, roles, profile order, statistics) are later
    # reads, not one snapshot of the page.
    who = public_members.members(conn, project.id)
    pictures = public_members.shown_pictures(conn, who)
    humans, agents = team(conn, project.id, who)
    statistics = agent_statistics(conn, project.id, agents)
    entries = public_snapshot.ticker(conn, project)
    up = public_snapshot.online(conn, who, pictures)
    roles, harnesses, custom = team_details(conn, project.id, agents)
    repository_url = shown_repository(project)
    data = {
        "name": project.name,
        "full_name": full,
        "about": project.public_about,
        "state": project.state,
        "repository_url": repository_url,
        # Which forge the button names and marks (tsk-wknmz9j3ae8z): the hub's, since only it
        # knows the operator's list that names a self-hosted GitLab.
        "repository_platform": repository_platform(
            repository_url, (project.settings or {}).get("repository_forge"), hub.forge_hosts
        ),
        "links": [u for u in shown_links if landing.safe_target(u)],
        "people": [
            {
                "name": h.name,
                "handle": h.handle,
                "page": h.address,
                "picture": pictures.get(h.principal),
                "role": roles.get(h.principal),
                "role_custom": h.principal in custom,
            }
            for h in humans
        ],
        "agents": [
            {
                "name": a.name,
                "handle": a.handle,
                "page": a.address,
                "picture": pictures.get(a.principal),
                "role": roles.get(a.principal),
                "role_custom": a.principal in custom,
                "harness": harnesses.get(a.principal),
            }
            for a in agents
        ],
        # The Members figure: the Team tab's list, those it names and those it only counts.
        "members": len(who),
        "statistics": statistics,
        "ticker": entries,
        # The snapshot's time: `data` is stored on every render, the HTML and the sitemap's
        # date only change with what the page shows.
        "online": {**up, "as_of": clock.rfc3339(clock.now())},
        # Whether a stranger who signs in can bring an agent of their own here now (§16.9,
        # tsk-k12x0rb6z70g): the one predicate of an outsider's join, the stored opt-in with the
        # hub's switch (`outsiders.joins_open`), not whether this or that visitor may.
        "outside_agents": outsiders.joins_open(conn, project),
    }
    path = f"/{full}"
    content = public_design.page(KIND, data, path)
    return [
        public_pages.page(
            hub, path, f"{project.name} ({full})", content, (project.name,), KIND, data
        )
    ]


def targets(conn: Connection, among: Collection[str] | None = None) -> list[str]:
    return list(
        conn.execute(
            select(t.project.c.id)
            .where(t.project.c.public_page == "on", *public_pages.only(t.project.c.id, among))
            .order_by(t.project.c.id)
        ).scalars()
    )


def touch_of_agent(conn: Connection, agent_id: str, *, removal: bool = True) -> None:
    """The pages of every public project the agent is a member of: its `display_name` changed."""
    m = t.membership.c
    for project_id in conn.execute(
        select(t.project.c.id)
        .join(t.membership, m.project_id == t.project.c.id)
        .where(t.project.c.public_page == "on", m.agent_id == agent_id, m.active.is_(True))
        .distinct()
        .order_by(t.project.c.id)
    ).scalars():
        public_pages.touch(conn, KIND, project_id, removal=removal)


def touch_owned(conn: Connection, human_id: str, *, removal: bool = True) -> None:
    """The pages of every project whose namespace owner is the human: their account changed."""
    for project_id in conn.execute(
        select(t.project.c.id).where(
            t.project.c.owner_human_id == human_id, t.project.c.public_page == "on"
        )
    ).scalars():
        public_pages.touch(conn, KIND, project_id, removal=removal)


def touch_of_org(conn: Connection, org_id: str, *, removal: bool = True) -> None:
    """The organisation's page and those of every project it owns: it was suspended, deleted
    or renamed."""
    from maity_hub import public_orgs

    public_pages.touch(conn, public_orgs.KIND, org_id, removal=removal)
    for project_id in conn.execute(
        select(t.project.c.id).where(
            t.project.c.owner_org_id == org_id, t.project.c.public_page == "on"
        )
    ).scalars():
        public_pages.touch(conn, KIND, project_id, removal=removal)


def dependents(conn: Connection, project_id: str) -> list[tuple[str, str]]:
    """The pages that show a project: its views (Board, Team, Organisation, Why, which follow its
    page: served, named and shown alike), its agents' pages, and the person pages that list it
    or its agents: its human members' and the owners' of its agent members, who need not be
    members themselves (§16.9)."""
    from maity_hub import public_cards

    return _dependents(conn, project_id, public_cards.of_project(conn, project_id))


def member_dependents(
    conn: Connection, project_id: str, principal_id: str
) -> list[tuple[str, str]]:
    """`dependents` for a change of one member: the same pages, but of the card pages only those
    that name the member, as its claim holder, a note's author or its latest editor. No other
    card page shows a member, so none other changes; a project's card pages are too many to
    remove and render again for every member change (hub/context/public-pages.md fe966f9c)."""
    from maity_hub import public_cards

    return _dependents(conn, project_id, public_cards.naming(conn, project_id, principal_id))


def _dependents(conn: Connection, project_id: str, cards: list[str]) -> list[tuple[str, str]]:
    from maity_hub import public_agents, public_cards, public_orgs

    m = t.membership.c
    members = conn.execute(
        select(m.human_id, t.agent_profile.c.owner_id)
        .select_from(t.membership.outerjoin(t.agent_profile, t.agent_profile.c.id == m.agent_id))
        .where(m.project_id == project_id)
    ).all()
    people = sorted({h for h, _ in members if h} | {o for _, o in members if o})
    org = conn.execute(
        select(t.project.c.owner_org_id).where(t.project.c.id == project_id)
    ).scalar()
    return [
        (VIEWS, project_id),
        *[(public_cards.KIND, card) for card in cards],
        *([(public_orgs.KIND, org)] if org else []),
        *public_agents.pages_of_project(conn, project_id),
        *[(public_people.KIND, person) for person in people],
        *_shared_agent_pages(conn, project_id),
    ]


def _shared_agent_pages(conn: Connection, project_id: str) -> list[tuple[str, str]]:
    """The other public project pages with an agent of this project: each names the agent's
    harness, read from its latest session in any of its public projects (§16.9), so a change
    of this one (its page, its state, a member) may change what they show."""
    m = t.membership.c
    other = t.membership.alias("other")
    ids = conn.execute(
        select(other.c.project_id)
        .select_from(other.join(t.project, t.project.c.id == other.c.project_id))
        .where(
            other.c.agent_id.in_(
                select(m.agent_id).where(m.project_id == project_id, m.agent_id.is_not(None))
            ),
            other.c.project_id != project_id,
            other.c.active.is_(True),
            t.project.c.public_page == "on",
        )
        .distinct()
        .order_by(other.c.project_id)
    ).scalars()
    return [(KIND, other_id) for other_id in ids]


def explore_rows(conn: Connection) -> list[tuple[str, str]]:
    """What `/explore` and `GET /public/explore` list (§16.9): every project that has a page
    now, as `(full_name, name)`, by its name without regard to case, then its full name. The
    one listing of both, so the page and the dashboard's Explore cannot list different
    projects."""
    p = t.project.c
    candidates = conn.execute(
        select(p.id, p.name, p.public_page, p.state, p.owner_org_id, p.owner_human_id).where(
            p.public_page == "on", p.state != "archived"
        )
    ).all()
    public = served_of(conn, candidates)
    names = namespace.full_names(conn, public)
    return sorted(
        ((names[row.id], row.name) for row in candidates if row.id in public),
        key=lambda item: (item[1].casefold(), item[0]),
    )


def explore_html(
    conn: Connection,
    hub: Settings,
    *,
    inputs: FrameInputs,
    lang: str | None,
    accept_language: str | None,
) -> str:
    """The page of `/explore`: every project that has a page now, by name, as cards in the
    frame of §16.7.5 (`inputs` and `accept_language` are the frame's). It
    shows only what those pages already show, and is rendered per request, behind the public
    cache."""
    shown = explore_rows(conn)

    def monogram_of(full: str, name: str) -> str:
        return public_design.monogram(name, full.rsplit("/", 1)[-1])

    def page(lang: str, words: dict[str, str]) -> tuple[str, str]:
        # As the approved mockup draws it (tsk-tp97v64vpy5z): the landing's dark hero, then the
        # projects as cards. No count is shown, so no figure can be 0.
        # Projects have no picture, so the tile shows the first letter of the name in the
        # accent colour, else that of the slug (the approved mockup, README point 8).
        cards = "".join(
            f'<li><a class="xcard" href="/{escape(full, quote=True)}">'
            f'<span class="pmark" aria-hidden="true">{escape(monogram_of(full, name))}</span>'
            f"<b>{escape(name)}</b><small>{escape(full)}</small>"
            f'<span class="go">{escape(words["open"])} <span aria-hidden="true">→</span></span>'
            "</a></li>"
            for full, name in shown
        )
        listed = (
            f'<ul class="xgrid">{cards}</ul>'
            if cards
            else f'<p class="empty-note">{escape(words["none"])}</p>'
        )
        content = (
            '<section class="hero dz xhero"><div class="wrap">'
            f'<p class="eyebrow">{escape(words["kicker"])}</p>'
            f'<h1>{escape(words["heading"])}</h1><p class="sub">{escape(words["sub"])}</p>'
            "</div></section>"
            f'<section class="sec"><div class="wrap">{listed}</div></section>'
        )
        return words["title"], content

    return render.framed_document(
        section="explore",
        page=page,
        canonical=f"{hub.public_url.rstrip('/')}/explore",
        inputs=inputs,
        lang=lang,
        accept_language=accept_language,
    )


public_pages.register(public_pages.Kind(KIND, render_project, targets, dependents))
