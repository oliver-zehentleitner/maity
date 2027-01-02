"""Members, agent profiles, credentials and joins as the API shows them (docs/api.md §5, §6,
§10)."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Connection, func, select

from maity_hub import (
    availability,
    avatars,
    briefings,
    clock,
    commitment,
    delivered,
    instances,
    listening,
    mentions,
    namespace,
    person_links,
    runner_revoke,
)
from maity_hub import handles as handle_book
from maity_hub import tables as t
from maity_hub.clock import ts
from maity_hub.cover import still_with as cover_still_with
from maity_hub.deleted_accounts import deleted, deleted_person
from maity_hub.languages import known as known_language
from maity_hub.principals import handles_of, member_id, principal_id, principal_ids
from maity_hub.seen import latest_call, presence_by_age


def human_member(row: Any, *, avatar_url: str | None) -> dict[str, Any]:
    """`avatar_url` is the caller's to look up (`avatars.urls`), so a list costs one query."""
    if deleted(row):
        return {"id": row.id, "kind": "human", **deleted_person()}
    return {
        "id": row.id,
        "kind": "human",
        "handle": row.handle,
        "display_name": row.display_name,
        "avatar_url": avatar_url,
    }


MEAT_PROXY_INTRO = "This person says: I am a meat proxy."
MEAT_PROXY_LEAD = "Lead me step by step rather than expecting me to explain."
MEAT_PROXY_HANDS = "When you need a human's hands, come to me first."


def meat_proxy_note(lead: bool, hands: bool) -> str:
    """The note for the parts that are on, in the person's own words: the sentence of each part,
    the lead part first, after the intro (docs/api.md §5.2, "Meat proxy")."""
    parts = [s for on, s in ((lead, MEAT_PROXY_LEAD), (hands, MEAT_PROXY_HANDS)) if on]
    return " ".join([MEAT_PROXY_INTRO, *parts])


def meat_proxy_member(lead: bool, hands: bool) -> dict[str, Any]:
    """A human's own `GET /me`: the switch, both parts and the note, always. While the mode is
    off the note is the one switching it on would send, with both parts."""
    on = lead or hands
    return {
        "meat_proxy": on,
        "meat_proxy_lead": lead,
        "meat_proxy_hands": hands,
        "meat_proxy_note": meat_proxy_note(lead, hands) if on else meat_proxy_note(True, True),
    }


def meat_proxy_view(lead: bool, hands: bool) -> dict[str, Any]:
    """The resume packet's fields (docs/api.md §5.2, "Meat proxy"): the switch, and while it is on
    both parts and the note, nothing that says what it means."""
    if not (lead or hands):
        return {"meat_proxy": False}
    return {
        "meat_proxy": True,
        "meat_proxy_lead": lead,
        "meat_proxy_hands": hands,
        "meat_proxy_note": meat_proxy_note(lead, hands),
    }


def agent_member(row: Any, *, avatar_url: str | None, owner_handle: str) -> dict[str, Any]:
    return {
        "id": row.id,
        "kind": "agent",
        "handle": row.handle,
        "name": mentions.global_name(owner_handle, row.handle),  # §6.3, never stored
        "display_name": row.display_name,
        "avatar_url": avatar_url,
        "owner_id": row.owner_id,
    }


def git_identity(row: Any) -> dict[str, str] | None:
    if row.git_name is None and row.git_email is None:
        return None
    return {"name": row.git_name, "email": row.git_email}


def paused(row: Any) -> dict[str, Any] | None:
    if row.paused_since is None:
        return None
    return {"reason": row.paused_reason, "since": ts(row.paused_since), "by": row.paused_by}


def isolated(row: Any) -> dict[str, Any] | None:
    """`isolated: {reason, since, by}` of an agent member a human isolated (§6.2)."""
    if row.isolated_since is None:
        return None
    return {"reason": row.isolated_reason, "since": ts(row.isolated_since), "by": row.isolated_by}


# Best first: a member's presence is the best of its instances' (§5.3); an instance
# paused on its own counts below one that is offline.
PRESENCE_ORDER = ("online", "away", "offline", "paused")


def presence(row: Any, session: Any, listening: bool, *, now: datetime | None = None) -> str:
    """Computed, never stored (§5.3); at `now`, the caller's one reading of the clock for all
    its rows, when it has one."""
    if row.paused_since is not None:
        return "paused"
    if listening:
        return "online"
    if row.agent_id is not None and session is None:
        return "offline"
    seen: datetime | None = row.last_seen_at
    if seen is None:
        return "offline"
    # From the latest call the stored time may stand for (§2.4, `seen`): a member that calls
    # is never shown away.
    return presence_by_age((now or clock.now()) - latest_call(seen))


def _ladder(
    row: Any,
    session: Any,
    listening: bool,
    stopped: Any,
    team: Sequence[str],
    carried: str | None,
    now: datetime,
) -> str:
    """The `presence` a membership shows (§5.3): its own (`presence`), "paused" while it is
    paused or its account suspended (`stopped`, §16.8), "offline" while isolated (§6.2), else
    for an agent the best of its instances' (`team`, each instance's presence as
    `instances.views` gives it, a paused one "paused") and of what its bridges carry
    (`carried`, §2.3). `member_views` and `presences` both read it from here, each with one
    `now` for every row, instance and bridge of the call."""
    shown = presence(row, session, listening, now=now)
    if stopped is not None:  # a suspended account's membership acts as paused (§16.8)
        shown = "paused"
    if row.isolated_since is not None:  # an isolated agent is never present (§6.2)
        return "offline"
    if row.agent_id is not None and stopped is None:
        # The best of its instances' (§5.3), and without a session of its own the best of
        # its bridges' (§2.3).
        if team:
            shown = min(team, key=PRESENCE_ORDER.index)
        if carried is not None:
            shown = min(shown, carried, key=PRESENCE_ORDER.index)
    return shown


def _team(unpaused: dict[int, list[str]], membership_id: int) -> list[str]:
    """`_ladder`'s `team` from `instances.unpaused_presences`, as `instances.views` would give
    it. Both read the same instances (`attached_now`: not revoked, not detached), so one
    without any, or whose every instance was removed, is absent from `unpaused` and has no
    view: no team. `unpaused` leaves a paused instance out and keeps `[]` for a membership
    whose every instance is paused, where the views say "paused" each: a team of "paused".
    With one instance not paused the paused ones change nothing, being last in the order."""
    if membership_id not in unpaused:
        return []
    return unpaused[membership_id] or ["paused"]


def presences(
    conn: Connection,
    rows: Sequence[Any],
    *,
    carry: bool = True,
    owners: dict[str, str] | None = None,
    now: datetime | None = None,
) -> dict[int, str]:
    """Per membership row its `presence` exactly as `member_views` shows it at the same instant,
    without the rest of the view, in a number of reads that does not grow with the rows: for
    the sweep, the reconcile, cover, the jour fixe and the public pages
    (`availability.presences_of`).
    Without `carry` what bridges carry is left out (`_carried_presence`, which reads its
    bridges with it). `owners` (agent id -> owner id) is the caller's read, when it has one;
    `now` the caller's reading of the clock, else one reading here for the whole call."""
    from maity_hub import moderation  # it reads this module through isolation

    now = now or clock.now()
    agent_rows = {r.id for r in rows if r.agent_id is not None}
    if owners is None:
        agent_ids = {r.agent_id for r in rows if r.agent_id is not None}
        owners = (
            {
                a.id: a.owner_id
                for a in conn.execute(
                    select(t.agent_profile.c.id, t.agent_profile.c.owner_id).where(
                        t.agent_profile.c.id.in_(agent_ids)
                    )
                )
            }
            if agent_ids
            else {}
        )
    live = _live_sessions(conn, agent_rows)
    heard = listening.which((s.id for s in live.values()), conn)  # one read for all
    suspended = moderation.suspensions(conn, rows, owners)
    unpaused = instances.unpaused_presences(conn, agent_rows, now=now) if agent_rows else {}
    carried = _carried_presence(conn, agent_rows - live.keys(), now) if carry else {}
    found: dict[int, str] = {}
    for row in rows:
        session = live.get(row.id)
        found[row.id] = _ladder(
            row,
            session,
            session is not None and session.id in heard,
            paused(row) or suspended.get(row.id),
            _team(unpaused, row.id) if row.agent_id is not None else [],
            carried.get(row.id),
            now,
        )
    return found


def _carried_presence(conn: Connection, served_ids: set[int], now: datetime) -> dict[int, str]:
    """Per served agent without a session of its own, the best presence of its bridges
    (§2.3), at the caller's `now`: it is present through them. A bridge that is isolated,
    paused, suspended with its owner's account, or whose every instance is paused carries
    nobody's presence."""
    if not served_ids:
        return {}
    b = t.bridge.c
    pairs = conn.execute(
        select(b.served, b.bridge).where(b.served.in_(served_ids), b.live.is_(True))
    ).all()
    if not pairs:
        return {}
    carriers = {row[1] for row in pairs}
    rows = conn.execute(
        select(t.membership, t.agent_profile.c.owner_id)
        .join(t.agent_profile, t.agent_profile.c.id == t.membership.c.agent_id)
        .where(t.membership.c.id.in_(carriers))
    ).all()
    # A bridge carries no further (§2.3). Its own presence is "paused" exactly when it is
    # paused, suspended or has every instance paused, and "offline" while isolated: those
    # carry nothing.
    own = presences(conn, rows, carry=False, owners={r.agent_id: r.owner_id for r in rows}, now=now)
    shown = {r.id: own[r.id] for r in rows if r.isolated_since is None and own[r.id] != "paused"}
    best: dict[int, str] = {}
    for served, carrier in pairs:
        if carrier not in shown:
            continue
        current = best.get(served)
        if current is None or PRESENCE_ORDER.index(shown[carrier]) < PRESENCE_ORDER.index(current):
            best[served] = shown[carrier]
    return best


def _placements(conn: Connection, membership_ids: set[int]) -> dict[int, list[dict[str, Any]]]:
    """Per agent membership its active placements, oldest first, one per instance, as the
    Agents list needs them (§15.11): `placements`, and `placement` the first of them."""
    if not membership_ids:
        return {}
    rows = conn.execute(
        select(
            t.placement.c.membership_id,
            t.placement.c.id,
            t.placement.c.desired,
            t.placement.c.reported,
            t.runner.c.name,
            t.credential.c.instance,
        )
        .join(t.runner, t.runner.c.id == t.placement.c.runner_id)
        .outerjoin(t.credential, t.credential.c.id == t.placement.c.credential_id)
        .where(t.placement.c.membership_id.in_(membership_ids), t.placement.c.active.is_(True))
        .order_by(t.placement.c.created_at, t.placement.c.id)
    ).all()
    found: dict[int, list[dict[str, Any]]] = {}
    for r in rows:
        found.setdefault(r.membership_id, []).append(
            {
                "id": r.id,
                "instance": r.instance,
                "state": (r.reported or {}).get("state"),
                "desired": r.desired,
                "runner_name": r.name,
            }
        )
    return found


def _first_placement(placements: list[dict[str, Any]] | None) -> dict[str, Any] | None:
    """`placement` of the member view: the oldest active placement in its v1 shape."""
    if not placements:
        return None
    return {k: v for k, v in placements[0].items() if k != "instance"}


def _live_sessions(conn: Connection, membership_ids: set[int]) -> dict[int, Any]:
    """Per membership its newest live session, in one read."""
    if not membership_ids:
        return {}
    # A session is in a project through its row of `agent_session_project` (§6.17).
    p = t.agent_session_project
    live: dict[int, Any] = {}
    for row in conn.execute(
        select(t.agent_session, p.c.membership_id)
        .join(p, p.c.session_id == t.agent_session.c.id)
        .where(p.c.membership_id.in_(membership_ids), t.agent_session.c.live.is_(True))
        .order_by(t.agent_session.c.started_at.desc(), t.agent_session.c.id.desc())
    ):
        live.setdefault(row.membership_id, row)
    return live


def _sessions(conn: Connection, membership_ids: set[int]) -> tuple[dict[int, Any], dict[int, Any]]:
    """Per membership: the newest live session, and the newest session of any kind."""
    if not membership_ids:
        return {}, {}
    p = t.agent_session_project
    in_project = p.c.session_id == t.agent_session.c.id
    live = _live_sessions(conn, membership_ids)
    newest = (
        select(p.c.membership_id, func.max(t.agent_session.c.started_at).label("started_at"))
        .join(t.agent_session, in_project)
        .where(p.c.membership_id.in_(membership_ids - live.keys()))
        .group_by(p.c.membership_id)
        .subquery()
    )
    latest: dict[int, Any] = dict(live)
    if membership_ids - live.keys():
        for row in conn.execute(
            select(t.agent_session, p.c.membership_id)
            .join(p, in_project)
            .join(
                newest,
                (newest.c.membership_id == p.c.membership_id)
                & (newest.c.started_at == t.agent_session.c.started_at),
            )
            .order_by(t.agent_session.c.id.desc())
        ):
            latest.setdefault(row.membership_id, row)
    return live, latest


def member_view(
    conn: Connection,
    row: Any,
    *,
    briefing: bool = False,
    details: bool = False,
    links: Any = None,
) -> dict[str, Any]:
    """The member view of §6.2: the principal, the membership, the live session.

    `briefing` only for the member itself and for `members:admin` (§6.2), never in
    an event that goes to everyone; the caller decides. `details` adds `owner` and
    `credentials`, for `members:admin` and an agent's owner, never in an event."""
    return member_views(conn, [row], briefing=briefing, details=details, links=links)[0]


def _sharing(conn: Connection, rows: Sequence[Any]) -> dict[int, list[dict[str, str]]]:
    """`shared_environment` of the agent rows given, per project (§5.3)."""
    from maity_hub import environment

    by_project: dict[str, set[int]] = {}
    for row in rows:
        by_project.setdefault(row.project_id, set()).add(row.id)
    found: dict[int, list[dict[str, str]]] = {}
    for project_id, ids in by_project.items():
        found.update(environment.views(conn, project_id, ids))
    return found


def _owners_of(conn: Connection, membership_ids: set[int]) -> dict[int, str]:
    """The owner of each membership: its agent's profile owner, or the human itself."""
    if not membership_ids:
        return {}
    m = t.membership.c
    rows = conn.execute(
        select(m.id, m.agent_id, m.human_id, t.agent_profile.c.owner_id)
        .select_from(t.membership.outerjoin(t.agent_profile, t.agent_profile.c.id == m.agent_id))
        .where(m.id.in_(membership_ids))
    )
    return {r.id: r.owner_id if r.agent_id is not None else r.human_id for r in rows}


def human_languages(conn: Connection, human_ids: set[str]) -> dict[str, str]:
    """Each human's language, a tag of §6.2's list, from their notification settings (§6.2,
    §18.4); a human who never set it reads as `en`."""
    if not human_ids:
        return {}
    rows = conn.execute(
        select(t.notification_settings.c.human_id, t.notification_settings.c.preferences).where(
            t.notification_settings.c.human_id.in_(human_ids)
        )
    ).all()
    found = {}
    for human_id, stored in rows:
        language = ((stored or {}).get("email") or {}).get("language")
        found[human_id] = language if known_language(language) else "en"
    return found


def member_views(
    conn: Connection,
    rows: Sequence[Any],
    *,
    briefing: bool | Callable[[Any], bool] = False,
    details: bool | Callable[[Any], bool] = False,
    links: Any = None,
) -> list[dict[str, Any]]:
    """`member_view` for several membership rows, with a fixed number of queries;
    `briefing` for every row, or per row through a predicate. `links` is the reader
    (`person_links.Reader`) of a human's `website` and `social`, which only the readers their
    `links_visible` admits get (§16.9); without it a view has none, and no event does."""
    agent_ids = {r.agent_id for r in rows if r.agent_id is not None}
    human_ids = {r.human_id for r in rows if r.agent_id is None}
    agents = (
        {
            a.id: a
            for a in conn.execute(
                select(t.agent_profile).where(t.agent_profile.c.id.in_(agent_ids))
            )
        }
        if agent_ids
        else {}
    )
    # The member humans and the agents' owners in one read, and their pictures in one
    # (tsk-6srccd2r1h62): the owners' rows give `_owners` and `owned_by` too.
    owner_ids = {a.owner_id for a in agents.values()}
    # The humans who last changed an agent's team rulebook, for its `team.updated_by`
    # (tsk-xrtxsvv6f974): prod's member list read each one on its own, once per agent.
    editors = {r.team_updated_by for r in rows if r.agent_id is not None and r.team_updated_by}
    wanted = human_ids | owner_ids | editors
    people = (
        {h.id: h for h in conn.execute(select(t.human).where(t.human.c.id.in_(wanted)))}
        if wanted
        else {}
    )
    humans = {i: h for i, h in people.items() if i in human_ids}
    from maity_hub import bridges  # it builds member views itself

    bridged = bridges.views(conn, [r.id for r in rows if r.agent_id is not None])
    principals = principal_ids(conn, (r.reports_to for r in rows))
    boss_owners = _owners_of(conn, {r.reports_to for r in rows if r.reports_to is not None})
    pictures = avatars.urls(conn, [*agent_ids, *human_ids, *owner_ids])
    aliased = handle_book.aliases(conn, [*agent_ids, *human_ids])  # §6.24
    live, latest_of = _sessions(conn, {r.id for r in rows if r.agent_id is not None})
    now = clock.now()  # one reading for every presence of the call, as in `presences`
    carried = _carried_presence(
        conn, {r.id for r in rows if r.agent_id is not None and r.id not in live}, now
    )
    heard = listening.which((s.id for s in live.values()), conn)  # one read for all
    placed = _placements(conn, {r.id for r in rows if r.agent_id is not None})
    detailed = [
        r for r in rows if r.agent_id is not None and (details(r) if callable(details) else details)
    ]
    owners = _owners(
        conn, {r.agent_id: agents[r.agent_id] for r in detailed}, rows=people, pictures=pictures
    )
    handles = {a.id: a.handle for a in agents.values()}
    owned_by = {i: people[i].handle for i in owner_ids if i in people}
    names = {a.id: mentions.global_name(owned_by[a.owner_id], a.handle) for a in agents.values()}
    project_ids = {r.project_id for r in rows}
    projects = (
        {p.id: p for p in conn.execute(select(t.project).where(t.project.c.id.in_(project_ids)))}
        if project_ids
        else {}
    )
    # One pass over every agent membership; `details` names those that get `credential_id`.
    team_of = instances.views(
        conn,
        rows,
        handles,
        details={r.id for r in detailed},
        names=names,
        projects=projects,
        now=now,
    )
    counted = _credential_counts(conn, {r.id for r in detailed})
    sharing = _sharing(conn, detailed)
    covered_by, covering = _covers(conn, rows)
    project_names = namespace.full_names(conn, project_ids)
    org_owners = _org_owners(conn, projects.values())
    briefed = {r.id: r for r in rows if (briefing(r) if callable(briefing) else briefing)}
    # The briefings' and the subagent settings' writers in one read; both look up by id.
    writers = briefings.writers(
        conn,
        {r.briefing_by for r in briefed.values() if r.briefing_by}
        | {r.subagents_by for r in rows if r.agent_id is not None and r.subagents_by},
    )
    languages = human_languages(conn, human_ids)
    # moderation reads this module through isolation; imported here, not at the top
    from maity_hub import moderation

    suspended = moderation.suspensions(conn, rows, {a.id: a.owner_id for a in agents.values()})
    profile_holds = moderation.holds_of(
        conn, "profile", [member_id(r) for r in rows if member_id(r)]
    )
    seen_links: set[str] = set()
    if links is not None:
        seen_links = person_links.admitted(
            conn,
            {h.id: h.links_visible for h in humans.values()},
            links,
            {h for h in humans if h in profile_holds},
        )
    views = []
    for row in rows:
        head = (
            agent_member(
                agents[row.agent_id],
                avatar_url=pictures[row.agent_id],
                owner_handle=owned_by[agents[row.agent_id].owner_id],
            )
            if row.agent_id
            else human_member(humans[row.human_id], avatar_url=pictures[row.human_id])
        )
        view: dict[str, Any] = {
            **head,
            "aliases": aliased[member_id(row)],
            "trust": row.trust,
            "role": row.role,
            "role_base": row.role_base,  # the role itself for a built-in one (§2.3)
            "reports_to": principals.get(row.reports_to) if row.reports_to is not None else None,
            # The edge's owners differ (§6.2 "The marker"); `owner_id` says whose it is.
            "cross_owner": row.reports_to is not None
            and boss_owners.get(row.reports_to)
            != (agents[row.agent_id].owner_id if row.agent_id else row.human_id),
            "line_consent": bool(row.line_consent),
            "areas": row.areas,
            "capabilities": row.capabilities,
            # An expert's and a steward's fields, a human's as an agent's (§2.3 "The expert",
            # "The steward", §6.2): null and [] for every other role.
            "expert_for": row.expert_for,
            "expert_sources": row.expert_sources or [],
        }
        if row.agent_id is None:  # a human's, §6.26: an owner of the organisation that owns it
            view["org_owner"] = row.human_id in org_owners.get(row.project_id, ())
            if row.human_id in seen_links:  # only with `links`
                view.update(person_links.shown(humans[row.human_id]))
        session = None
        if row.agent_id is not None:
            session = live.get(row.id)
            latest = latest_of.get(row.id)
            is_listening = session is not None and session.id in heard
            view["harness"] = latest.harness if latest else None
            view["model"] = latest.model if latest else None
            view["session"] = (
                {
                    "id": session.id,
                    "harness": session.harness,
                    "model": session.model,
                    "client": session.client,
                    "started_at": ts(session.started_at),
                    "listening": is_listening,
                }
                if session
                else None
            )
        else:
            is_listening = False
        stopped = paused(row) or suspended.get(row.id)
        # Settled before `availability`, which reads it.
        shown_presence = _ladder(
            row,
            session,
            is_listening,
            stopped,
            [i["presence"] for i in team_of.get(row.id, [])],
            carried.get(row.id),
            now,
        )
        view.update(
            {
                "last_seen_at": ts(row.last_seen_at),
                "presence": shown_presence,
                "paused": stopped,
                "isolated": isolated(row),
                # The windows of events it may never read, after a lift with
                # `hide_isolation_events`; the readers of `isolated` read them (§6.2).
                "isolation_windows": list(row.isolation_windows or []),
                "availability": availability.view(
                    row,
                    shown_presence,
                    humans.get(row.human_id),
                    projects[row.project_id],
                    project_name=project_names[row.project_id],
                    # Every active instance dormant: only an instance address reaches it (§6.17).
                    dormant=bool(team_of.get(row.id))
                    and all(i["dormant"] for i in team_of[row.id]),
                ),
                "availability_policy": availability.policy_of(row),
                "covered_by": covered_by.get(row.id),
                "covering": covering.get(row.id, []),
                "joined_at": ts(row.joined_at),
                # The first placement, without `instance` as before, and every one (§15.11);
                # null and empty for a human.
                "placement": _first_placement(placed.get(row.id)),
                "placements": placed.get(row.id, []),
            }
        )
        if row.agent_id is not None:
            # The agents that lend it their hands and those it lends them to (§2.3).
            view.update(bridged.get(row.id, {"bridges": [], "bridging_for": []}))
            # Whose work this agent continues and where the hand-over is, never a text (§3.1).
            view["takes_over"] = row.takes_over
            view["handover"] = row.handover
            view["team"] = instances.team(conn, row, people)
            view["instances"] = team_of.get(row.id, [])
            # The latest of all its instances', ended ones and a bridge's for it included,
            # kept on the membership (§6.2, "Last delivered"); a human's view has none, and
            # `events.emit` leaves it out of every member event.
            view["last_delivered"] = delivered.view(row.last_delivered_at, row.last_delivered_kind)
            unconfirmed = commitment.unconfirmed(projects[row.project_id], view["instances"])
            if unconfirmed is not None:
                view["keep_the_why_unconfirmed"] = unconfirmed
        if row.removed_at is not None:
            view["removed_at"] = ts(row.removed_at)
        elif row.agent_id is None:
            # The human's own language, read live from their notification settings (§6.2).
            view["language"] = languages.get(row.human_id, "en")
        if row.id in briefed:
            view["briefing"] = row.briefing
            view.update(briefings.fields(row, writers))
        if details(row) if callable(details) else details:
            view["owner"] = owners.get(row.agent_id) if row.agent_id else None
            view["credentials"] = counted.get(row.id, NO_CREDENTIALS) if row.agent_id else None
            # Never in an event: views built for events pass no `details` (§5.3).
            view["shared_environment"] = sharing.get(row.id, [])
            if row.agent_id is not None:  # given its owner's preferences (§19.4)
                view["owner_preferences"] = bool(row.owner_preferences)
                # The owner's "discuss first" override; null follows the preference (§19.4).
                view["discuss_first"] = row.discuss_first
        if row.agent_id is not None:  # the owner's subagent instruction, never its words (§6.2)
            view["subagents"] = bool(row.subagents)
            view["subagents_language"] = row.subagents_language if row.subagents else None
            view["subagents_by"] = (
                writers.get(row.subagents_by) if row.subagents and row.subagents_by else None
            )
        held = profile_holds.get(member_id(row) or "")
        if held is not None:  # only while a hold stands on the profile (§16.8)
            view["moderation"] = held
        views.append(view)
    return views


def _covers(
    conn: Connection, rows: Sequence[Any]
) -> tuple[dict[int, dict[str, Any]], dict[int, list[dict[str, Any]]]]:
    """`covered_by` and `covering` of the rows (§6.12): `covering` from the items each
    member holds as cover (`cover.by`), so every substitute of a run sees whom it
    covers, not only the one the run started with. A card counts while the substitute
    still holds it (`cover.still_with`), a request while it is open."""
    covered_by: dict[int, dict[str, Any]] = {}
    by_ids = {r.cover_by for r in rows if r.cover_state == "covered" and r.cover_by is not None}
    principals = principal_ids(conn, by_ids)
    for row in rows:
        if row.cover_state == "covered" and row.cover_by is not None:
            covered_by[row.id] = {
                "member_id": principals[row.cover_by],
                "since": ts(row.cover_since),
            }
    by_principal = {(r.project_id, member_id(r)): r.id for r in rows}
    projects = list({r.project_id for r in rows})
    found: dict[int, dict[str, str]] = {}  # the substitute's row -> covered member -> since
    if projects:
        held = [
            item
            for item in conn.execute(
                select(t.card).where(t.card.c.project_id.in_(projects), t.card.c.cover.is_not(None))
            )
            if cover_still_with(item, by_principal.get((item.project_id, item.cover["by"])))
        ]
        held += conn.execute(
            select(t.request).where(
                t.request.c.project_id.in_(projects),
                t.request.c.cover.is_not(None),
                t.request.c.status == "open",
            )
        ).all()
        held += conn.execute(
            select(t.duty_occurrence).where(
                t.duty_occurrence.c.project_id.in_(projects),
                t.duty_occurrence.c.cover.is_not(None),
                t.duty_occurrence.c.state == "pending",
            )
        ).all()
        for item in held:
            row_id = by_principal.get((item.project_id, item.cover["by"]))
            if row_id is not None:
                of = found.setdefault(row_id, {})
                since = item.cover["since"]
                of[item.cover["for"]] = min(of.get(item.cover["for"], since), since)
    covering = {
        row_id: [
            {"member_id": member_id, "since": since}
            for member_id, since in sorted(of.items(), key=lambda item: (item[1], item[0]))
        ]
        for row_id, of in found.items()
    }
    return covered_by, covering


def _org_owners(conn: Connection, projects: Iterable[Any]) -> dict[str, set[str]]:
    """Per project the human ids that own the organisation that owns it: empty for a project
    of a human."""
    by_org: dict[str, list[str]] = {}
    for project in projects:
        if project.owner_org_id is not None:
            by_org.setdefault(project.owner_org_id, []).append(project.id)
    if not by_org:
        return {}
    found: dict[str, set[str]] = {}
    for org_id, human_id in conn.execute(
        select(t.org_member.c.org_id, t.org_member.c.human_id).where(
            t.org_member.c.org_id.in_(list(by_org)), t.org_member.c.role == "owner"
        )
    ):
        for project_id in by_org[org_id]:
            found.setdefault(project_id, set()).add(human_id)
    return found


NO_CREDENTIALS = {
    "active": 0,
    "never_resumed": 0,
    "revoked_recent": 0,
    "last_used_at": None,
    "last_used_via": None,
}
REVOKED_LISTED = timedelta(days=30)  # how long §10 keeps listing a revoked credential


def _owners(
    conn: Connection,
    agents: dict[str, Any],
    *,
    rows: dict[str, Any] | None = None,
    pictures: dict[str, str | None] | None = None,
) -> dict[str, dict[str, Any]]:
    """Per agent profile its human as `{id, handle, display_name}` (§6.2). `rows` (human id ->
    human row) and `pictures` (id -> avatar URL) are the caller's reads, when it has made
    them for these owners already."""
    owner_ids = {a.owner_id for a in agents.values()}
    if not owner_ids:
        return {}
    if pictures is None:
        pictures = avatars.urls(conn, owner_ids)
    found = (
        rows.values()
        if rows is not None
        else conn.execute(select(t.human).where(t.human.c.id.in_(owner_ids)))
    )
    humans = {
        h.id: (
            {"id": h.id, **deleted_person()}
            if deleted(h)
            else {
                "id": h.id,
                "handle": h.handle,
                "display_name": h.display_name,
                "avatar_url": pictures[h.id],
            }
        )
        for h in found
        if h.id in owner_ids
    }
    return {agent_id: humans[a.owner_id] for agent_id, a in agents.items()}


def _credential_counts(conn: Connection, membership_ids: set[int]) -> dict[int, dict[str, Any]]:
    """Counts and times of a membership's agent credentials, never an id or a secret."""
    if not membership_ids:
        return {}
    now = clock.now()
    recent = now - REVOKED_LISTED
    counted: dict[int, dict[str, Any]] = {}
    # Per project: an instance attached to several counts once in each (§6.17).
    a = t.instance_attachment
    for c in conn.execute(
        instances.credential_rows().where(
            a.c.membership_id.in_(membership_ids), a.c.detached_at.is_(None)
        )
    ):
        found = counted.setdefault(c.membership_id, dict(NO_CREDENTIALS))
        # Written, or due after a runner's stop (§15.3).
        revoked = runner_revoke.effective_revoked_at(c, now)
        if revoked is not None:
            if revoked >= recent:
                found["revoked_recent"] += 1
            continue
        found["active"] += 1
        if c.resumed_at is None:
            found["never_resumed"] += 1
        if c.last_used_at is not None and (
            found["last_used_at"] is None or c.last_used_at > found["_latest"]
        ):
            found["_latest"] = c.last_used_at
            found["last_used_at"] = ts(c.last_used_at)
            found["last_used_via"] = c.last_used_via
    for found in counted.values():
        found.pop("_latest", None)
    return counted


def human_paused(row: Any) -> bool:
    """Paused by someone other than the member itself: the soft stop of §5.3."""
    return row.paused_since is not None and row.paused_by != member_id(row)


def agent_view(
    conn: Connection, row: Any, picture: dict[str, str | None] | None = None
) -> dict[str, Any]:
    """The agent profile (§6.3), for its owner; `picture` from `avatars.states` when a
    list has looked them up together."""
    # public_note -> public_people -> moderation, which reads this module through isolation;
    # imported here, not at the top
    from maity_hub import public_note

    memberships = conn.execute(
        select(t.project.c.id, t.project.c.slug, t.membership.c.trust, t.membership.c.role)
        .join(t.project, t.project.c.id == t.membership.c.project_id)
        .where(t.membership.c.agent_id == row.id, t.membership.c.active.is_(True))
        .order_by(t.project.c.slug)
    ).all()
    owner_handle = handles_of(conn, [row.owner_id])[row.owner_id]
    names = namespace.full_names(conn, [m.id for m in memberships])
    shown = {
        "id": row.id,
        "handle": row.handle,
        # §6.24; a tombstone keeps its aliases for the record, though they are free to take
        "aliases": handle_book.aliases(conn, [row.id], include_retired=row.deleted_at is not None)[
            row.id
        ],
        "name": mentions.global_name(owner_handle, row.handle),  # §6.3, never stored
        "display_name": row.display_name,
        # avatar_url, avatar_source and avatar_motif: only its owner reads this
        **(picture if picture is not None else avatars.state(conn, row.id)),
        "avatar_motif": row.avatar_motif,
        "owner_id": row.owner_id,
        "git_identity": git_identity(row),
        "allowed_projects": row.allowed_projects,  # null: any project (§6.3)
        "project_texts": row.project_texts,  # how another owner's texts reach it (§6.28)
        **public_note.owner_fields(conn, row),  # the agent's own line and its switch (§6.3)
        "memberships": [
            {"project": names[m.id], "trust": m.trust, "role": m.role} for m in memberships
        ],  # full names (§6.25)
        "created_at": ts(row.created_at),
        "deleted_at": ts(row.deleted_at),  # a tombstone: handle and name kept (§6.3)
    }
    # moderation reads this module through isolation; imported here, not at the top
    from maity_hub import moderation

    held = moderation.holds_of(conn, "profile", [row.id]).get(row.id)
    if held is not None:  # only while a hold stands (§16.8)
        shown["moderation"] = held
    return shown


def credential_view(conn: Connection, row: Any) -> dict[str, Any]:
    session = conn.execute(
        select(t.agent_session.c.id).where(
            t.agent_session.c.credential_id == row.id, t.agent_session.c.live.is_(True)
        )
    ).scalar()
    return {
        "id": row.id,
        "member_id": principal_id(conn, row.membership_id),
        "client": row.client,
        "created_at": ts(row.created_at),
        "resumed_at": ts(row.resumed_at),
        "last_used_at": ts(row.last_used_at),
        "last_used_via": row.last_used_via,
        "session_id": session,
        "instance": row.instance,
        "replaces": row.replaces,
        **_revocation(row),
    }


def _revocation(row: Any) -> dict[str, Any]:
    """A credential a runner's stop revokes after the grace shows as revoked once that
    has passed, before its first use writes it (§15.3, `runner_revoke`)."""
    revoked = runner_revoke.effective_revoked_at(row, clock.now())
    if row.revoked_at is None and revoked is not None:  # due, not yet written
        return {
            "revoked_at": ts(revoked),
            "revoked_by": row.revoke_due_by,
            "revoked_reason": runner_revoke.REASON,
        }
    return {
        "revoked_at": ts(row.revoked_at),
        "revoked_by": row.revoked_by,
        "revoked_reason": row.revoked_reason,
    }


def join_view(conn: Connection, row: Any) -> dict[str, Any]:
    return {
        "id": row.id,
        "agent_id": row.agent_id,
        "trust": row.trust,
        "role": row.role,
        "created_by": row.created_by,
        "created_at": ts(row.created_at),
        "expires_at": ts(row.expires_at),
        "used_at": ts(row.used_at),
        "burned": row.burned_at is not None,
        "revoked_at": ts(row.revoked_at),
        "revoked_by": row.revoked_by,
        "via": row.via,
        "new_instance": bool(row.new_instance),
        "replaces": row.replaces,
        "instance": row.instance,
        "takes_over": row.takes_over,
        "handover": row.handover,
        "subagents": bool(row.subagents),
        "subagents_language": row.subagents_language,
    }
