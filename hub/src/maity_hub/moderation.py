"""Moderation (docs/api.md §16.8): what resolving an abuse report changes.

The instance admin gets exactly the authority the action needs over exactly the reported
target. The hub makes the change as actor `{kind: "moderation", report_id}` and writes the
event the change would write anyway. `hide` and `remove` leave a hold on the target that
ordinary writes cannot undo; `suspend` stops an account until the operator lifts it. On a
project of an organisation `suspend` marks the organisation instead, with a hold that `dismiss`
lifts as every hold (hub/context/orgs.md b0e24313).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Connection, delete, insert, select, update

from maity_hub import (
    account_deletion,
    agent_owners,
    attachment_store,
    clock,
    events,
    principal_locks,
    public_note,
    public_pages,
    public_projects,
    runner_revoke,
    runners,
    write_guard,
)
from maity_hub import tables as t
from maity_hub.auth import email_links, password_resets, revocation, sessions
from maity_hub.clock import ts
from maity_hub.errors import ApiError
from maity_hub.events import Actor, lock_project, lock_projects
from maity_hub.forge import Forge
from maity_hub.notifications import records
from maity_hub.principals import principal_id
from maity_hub.runners import live_credential_id

HOLDING = ("hide", "remove")
ENDED_BY = REVOKED_REASON = "suspended"


def actor(report_id: str) -> Actor:
    return Actor(None, report_id=report_id)


# --- holds ----------------------------------------------------------------------------------


def target_key(report: Any) -> tuple[str, str]:
    """The hold's stable key: a project by its id (a rename changes its full name), a
    message by `<project id>/<seq>`, a card or a profile by its own id."""
    if report.target_type == "project":
        return "project", str(report.project_id)
    if report.target_type == "message":
        return "message", f"{report.project_id}/{report.target_id}"
    return report.target_type, report.target_id


def hold(conn: Connection, target_type: str, target_id: str) -> Any | None:
    """The newest hold on the target, or None."""
    h = t.moderation_hold.c
    return conn.execute(
        select(t.moderation_hold)
        .where(h.target_type == target_type, h.target_id == target_id)
        .order_by(h.at.desc(), h.report_id.desc())
        .limit(1)
    ).first()


def holds_of(conn: Connection, target_type: str, ids: list[str]) -> dict[str, dict[str, Any]]:
    """The newest hold's view per target among `ids` that has one."""
    if not ids:
        return {}
    h = t.moderation_hold.c
    found: dict[str, dict[str, Any]] = {}
    for row in conn.execute(
        select(t.moderation_hold)
        .where(h.target_type == target_type, h.target_id.in_(ids))
        .order_by(h.at, h.report_id)
    ):
        found[row.target_id] = _hold_view(row)
    return found


def _hold_view(row: Any) -> dict[str, Any]:
    return {"action": row.action, "report_id": row.report_id, "at": ts(row.at)}


def view(row: Any | None) -> dict[str, Any] | None:
    """`moderation` in a held target's view (§16.8)."""
    return None if row is None else _hold_view(row)


def held() -> ApiError:
    return ApiError(
        403,
        "forbidden",
        "a moderation hold stands on this; only an instance admin lifts it",
        {"reason": "moderation_hold"},
    )


def stands(conn: Connection, target_type: str, target_id: str, *actions: str) -> bool:
    """Whether a hold of one of `actions` (any, when none is given) stands on the target:
    any of its holds, not the newest alone. Each report leaves its own, so a later `hide`
    from one report does not stand in for an earlier `remove` from another."""
    h = t.moderation_hold.c
    found = select(h.report_id).where(h.target_type == target_type, h.target_id == target_id)
    if actions:
        found = found.where(h.action.in_(actions))
    return conn.execute(found.limit(1)).first() is not None


def refuse_held(conn: Connection, target_type: str, target_id: str, *actions: str) -> None:
    """`moderation_hold` when a hold of one of `actions` (any, when none is given) stands."""
    if stands(conn, target_type, target_id, *actions):
        raise held()


# --- suspension -----------------------------------------------------------------------------


def account_suspended() -> ApiError:
    return ApiError(
        403, "account_suspended", "an instance admin suspended this account; it gets no access"
    )


def suspended(conn: Connection, human_id: str | None) -> bool:
    if human_id is None:
        return False
    at = conn.execute(select(t.human.c.suspended_at).where(t.human.c.id == human_id)).scalar()
    return at is not None


def refuse_suspended(conn: Connection, human_id: str | None) -> None:
    """Refuse an issue to a suspended account. The account lock is taken shared first, as
    every write of the account takes it (§2.9): a suspension in progress holds it
    exclusively, so the issue waits for it and then reads the column committed. Callers
    run this before their other locks, the order the suspension takes them in."""
    if human_id is None:
        return
    write_guard.share(conn, human_id)
    if suspended(conn, human_id):
        raise account_suspended()


def suspension_of(conn: Connection, membership: Any) -> dict[str, Any] | None:
    """A suspended account's membership acts as paused (§16.8, §5.3): the `paused` shape,
    or None. `suspensions` for this one membership, its agent's owner read here."""
    owner_of: dict[str, str] = {}
    if membership.agent_id:
        owner = agent_owners.owner_behind(conn, membership.agent_id)
        if owner is None:
            return None
        owner_of[membership.agent_id] = owner
    return suspensions(conn, [membership], owner_of).get(membership.id)


def _paused(at: Any) -> dict[str, Any]:
    """The `paused` shape of an account suspended since `at`."""
    return {"reason": "account suspended", "since": ts(at), "by": None}


def suspensions(conn: Connection, rows: Any, owner_of: dict[str, str]) -> dict[int, dict[str, Any]]:
    """`suspension_of` for several memberships in one query: membership id → `paused`
    shape, for those whose account is suspended. `owner_of` maps their agents to owners."""
    account = {r.id: (owner_of.get(r.agent_id) if r.agent_id else r.human_id) for r in rows}
    wanted = {a for a in account.values() if a is not None}
    if not wanted:
        return {}
    since = dict(
        conn.execute(
            select(t.human.c.id, t.human.c.suspended_at).where(
                t.human.c.id.in_(wanted), t.human.c.suspended_at.isnot(None)
            )
        ).all()
    )
    return {membership: _paused(since[a]) for membership, a in account.items() if a in since}


def _projects_to_lock(conn: Connection, runner_ids: list[str], own: Any) -> list[str]:
    """The projects a suspension locks, sorted: those of the account's live credentials,
    which their revocation locks, and for each of its runners what the owner's stop locks
    (`runner_revoke.projects_to_lock`, the rule `apply` itself follows below)."""
    from maity_hub.instances import attached_now, credential_join  # not at the top

    # Every project a live credential's revocation locks (`revocation.projects_of`): each one
    # it is attached to now, none it was detached from (§6.17), and its placements'.
    live = conn.execute(
        select(t.credential.c.id)
        .select_from(credential_join())
        .join(t.membership, t.membership.c.id == t.instance_attachment.c.membership_id)
        .where(attached_now(), own)
        .distinct()
    ).scalars()
    found = revocation.projects_of(conn, list(live))
    for runner_id in runner_ids:
        found.update(runner_revoke.projects_to_lock(conn, runner_id))
    return sorted(found)


def suspend(conn: Connection, human_id: str, report_id: str) -> None:
    """The account signs in no more, and every session and credential it holds ends at
    once: its agents' credentials (`suspended`) and its runners' credentials. Its runners
    are then stopped as under the owner's `agents: "stop"` (§15.3), whatever the projects'
    rule: their placements close, and the agent credentials they still name, which are
    other humans' agents, are revoked at once (`runner_revoked`). Nobody but the hub acts
    there, so no human is named as having done it.

    The order: the account lock first and exclusively (§2.9), so no issue that read the
    account before this commits hands out a credential after it; then the runners' live
    credentials and their rows, in the order a runner's own call takes them (credential,
    then runner); then, in one pass in the order of their ids, every project the
    revocations below lock, so none is taken out of that order; the human's own rows
    last, as project work locks the project before the human."""
    from maity_hub.instances import credential_join  # imported here, not at the top
    from maity_hub.routes import runners as runner_routes

    account_deletion.lock_account(conn, human_id)
    owned = runners.lock(conn, t.runner.c.owner_id == human_id, t.runner.c.removed_at.is_(None))
    runner_ids = [row.id for row in owned]
    m, c = t.membership.c, t.credential.c
    agents = select(t.agent_profile.c.id).where(t.agent_profile.c.owner_id == human_id)
    own = (m.human_id == human_id) | m.agent_id.in_(agents)
    for project_id in _projects_to_lock(conn, runner_ids, own):
        lock_project(conn, project_id)
    a = t.instance_attachment.c
    # One row per project a live credential was ever attached to (§6.17), its oldest first:
    # each is revoked whatever its attachments, and told only where it is attached now.
    credentials = conn.execute(
        select(c.id, m.project_id, m.agent_id, a.detached_at)
        .select_from(credential_join())
        .join(t.membership, m.id == a.membership_id)
        .where(c.revoked_at.is_(None), own)
        .order_by(c.id, a.attached_at, a.id)
    ).all()
    won: dict[str, bool] = {}
    for credential in credentials:
        # Said as a revocation by hand says it (§6.17), so the agent's owner sees why its
        # instances stopped; only the revocation that wins says it, in each project.
        if credential.id not in won:
            won[credential.id] = revocation.revoke(conn, credential.id, REVOKED_REASON, None)
        if won[credential.id] and credential.agent_id and credential.detached_at is None:
            events.emit(
                conn,
                credential.project_id,
                "credential_revoked",
                [f"member:{credential.agent_id}", "trust:owner"],
                {"credential_id": credential.id, "reason": REVOKED_REASON},
                actor=actor(report_id),
                subject=("credential", credential.id),
            )
    for runner_id in runner_ids:
        # `stop` whatever the projects' rule, so the instance rule passed is never read.
        applied = runner_revoke.apply(
            conn, runner_id, agents="stop", instance_rule="stop", removing=False, by=None
        )
        live = live_credential_id(conn, runner_id)
        if live is not None:
            revocation.revoke_runner_credential(conn, live, REVOKED_REASON, None, applied)
        else:  # a key revoked already: what the stop applied joins its record (§15.3)
            runner_routes.record_applied(conn, runner_id, applied)
    sessions.end_where(conn, t.human_session.c.human_id == human_id, ENDED_BY)
    email_links.void_human(conn, human_id)  # a mailed sign-in link or code dies too
    password_resets.void_human(conn, human_id)  # and a mailed reset link, for good (§2.10)
    conn.execute(
        update(t.human)
        .where(t.human.c.id == human_id, t.human.c.suspended_at.is_(None))
        .values(suspended_at=clock.now(), suspended_report=report_id)
    )


def unsuspend(conn: Connection, human_id: str) -> bool:
    """The operator lifts a suspension; True when one stood. Nothing comes back by itself:
    the account signs in again, and its agents join again."""
    lifted = (
        conn.execute(
            update(t.human)
            .where(t.human.c.id == human_id, t.human.c.suspended_at.isnot(None))
            .values(suspended_at=None, suspended_report=None)
        ).rowcount
        == 1
    )
    if lifted:
        public_pages.touch(conn, "person", human_id, removal=False)  # the page may return
        public_projects.touch_owned(conn, human_id, removal=False)
    return lifted


# --- the account a report concerns ----------------------------------------------------------


def _live_author(conn: Connection, report: Any) -> str | None:
    """The target's author as it stands, for a report whose copy was emptied."""
    if report.target_type == "profile":
        return str(report.target_id)
    if report.target_type == "project":
        return conn.execute(
            select(t.project.c.owner_id).where(t.project.c.id == report.project_id)
        ).scalar()
    if report.target_type == "card":
        created_by = conn.execute(
            select(t.card.c.created_by).where(t.card.c.id == report.target_id)
        ).scalar()
        return principal_id(conn, created_by)
    acted = conn.execute(
        select(t.event.c.actor_membership).where(t.event.c.seq == int(report.target_id))
    ).scalar()
    return principal_id(conn, acted)


def _author(conn: Connection, report: Any) -> str | None:
    """The target's author as the report's copy recorded it, else as it stands."""
    author = ((report.snapshot or {}).get("author") or {}).get("id")
    return _live_author(conn, report) if author is None else author


def account_of(conn: Connection, report: Any) -> str | None:
    """The account an action concerns (§16.8): a profile's account (an agent's owner's); a
    message's or card's author as the copy recorded them; a project's namespace owner at
    the time of the report. None when that account no longer exists."""
    author = report.target_id if report.target_type == "profile" else _author(conn, report)
    account = agent_owners.owner_behind(conn, author)
    if account is None:
        return None
    gone = conn.execute(select(t.human.c.deleted_at).where(t.human.c.id == account)).first()
    return None if gone is None or gone.deleted_at is not None else account


def org_of(conn: Connection, report: Any) -> str | None:
    """The organisation that owns the reported project (§6.26), by the owner the report's copy
    recorded, else as it stands: None for a project of a human and for every other target."""
    if report.target_type != "project":
        return None
    author = _author(conn, report)
    return author if isinstance(author, str) and author.startswith("org-") else None


# --- the actions ----------------------------------------------------------------------------


def suspend_org(conn: Connection, org_id: str, report: Any, note: str | None) -> list[str]:
    """`suspend` on a project of an organisation applies to the organisation, never to a person
    (§16.8, §6.26): it takes no new project and no transfer in, its page is off, every open
    transfer into it and every open invitation of it is withdrawn, and each of its projects that
    is not archived is archived as `remove` archives one. A hold on the organisation (`moderation`
    in its view) marks it, lifted as every hold is; its owners, admins and members are untouched.
    Returns the owners, whom the notice goes to."""
    from maity_hub import org_invitations, org_projects, orgs, project_names
    from maity_hub.routes.projects import archive_by_moderation

    org = orgs.lock(conn, org_id)
    if org is None:
        raise ApiError(
            400,
            "invalid",
            "the organisation no longer exists",
            {"fields": {"action": "no_org"}, "reason": "no_org"},
        )
    by = actor(report.id)
    reason = _reason(report, note)
    conn.execute(
        insert(t.moderation_hold).values(
            report_id=report.id,
            target_type="org",
            target_id=org_id,
            action="suspend",
            at=clock.now(),
        )
    )
    conn.execute(update(t.org).where(t.org.c.id == org_id).values(public_page="off"))
    project_names.withdraw_into(conn, org_id, reason)
    for project in org_projects.projects_of(conn, org_id):
        if project.state != "archived":
            archive_by_moderation(conn, project.id, reason, by)
    # Its open invitations end, as on deletion: none settles while the hold stands, and a
    # lifting restores none (§6.26). `settle` refuses a `go` that slips past this. After the
    # archive loop, still under the organisation's lock: the withdrawal's account record locks
    # the invitee's human row, which project work takes after the project's.
    org_invitations.withdraw_all(conn, org_id, "org_suspended")
    public_projects.touch_of_org(conn, org_id)  # none of its projects has a page now (§16.9)
    return org_projects.owners_of(conn, org_id)


def _reason(report: Any, note: str | None) -> str:
    return note or f"moderation: {report.reason}"


def _hide(conn: Connection, report: Any, note: str | None) -> None:
    """A project's public surfaces go off. A profile takes the owner's row lock before
    its hold is written, the same row a reset locks and the writers that ask
    `refuse_held` lock first; a message or a card has nothing else to switch off."""
    if report.target_type == "project":
        from maity_hub.routes.projects import hide_by_moderation

        hide_by_moderation(conn, report.project_id, _reason(report, note), actor(report.id))
    elif report.target_type == "profile":
        # The lock first: held until `apply` writes the hold, so a writer reads that hold.
        # No project lock is held yet here (a project hide locks its project above and takes
        # no profile row), so the order stays account, then project, then this row.
        principal_locks.lock_principal(conn, report.target_id)


def _reset_profile(conn: Connection, report: Any) -> None:
    from maity_hub import avatars

    owner = report.target_id
    agent = owner.startswith("agt-")
    table = t.agent_profile if agent else t.human
    if agent:
        # An agent's: its owner's account lock first, shared, as every change of an account
        # without its session takes it (`write_guard.share`), before the profile's row: the
        # deletion of that account takes it exclusively before its projects and the profiles
        # (`account_deletion.confirm`), so the two run one after the other.
        account = conn.execute(
            select(t.agent_profile.c.owner_id).where(t.agent_profile.c.id == owner)
        ).scalar()
        if account is not None:
            write_guard.share(conn, str(account))
    # The lock first: the name and the handle are read under it, so a name committed
    # after this reset started is reset too, and the hold is written after that.
    principal_locks.lock_principal(conn, owner)
    row = conn.execute(select(table).where(table.c.id == owner)).first()
    if row is None:
        return
    if agent:
        # Every project the reset writes in, in one pass in the order of their ids: those of
        # the note's open requests, which it withdraws, and those of the memberships, where
        # the picture is announced. Before the withdrawal locks the owner's human row
        # (`records.write`), as project work takes the project before the human.
        memberships = select(t.membership.c.project_id).where(
            t.membership.c.agent_id == owner, t.membership.c.active.is_(True)
        )
        lock_projects(
            conn,
            [*conn.execute(memberships).scalars(), *public_note.request_projects(conn, owner)],
        )
    before = avatars.state(conn, owner)
    avatars.remove_upload(conn, owner)
    if agent:  # its motif goes too: the generated picture shows (§16.8)
        avatars.clear_motif(conn, owner)
        # and its public note, a text that waits for its owner's go withdrawn (§6.3, §16.8)
        public_note.moderation_clear(conn, owner)
    avatars.announce(conn, owner, before, actor(report.id))
    if row.display_name != row.handle:
        conn.execute(update(table).where(table.c.id == owner).values(display_name=row.handle))


def _remove(
    conn: Connection,
    report: Any,
    note: str | None,
    fg: Forge,
    store: attachment_store.BlobStore | None,
) -> None:
    """Each with the note as its reason; the ordinary rules of who may do it do not apply
    to this one change (§16.8)."""
    by = actor(report.id)
    reason = _reason(report, note)
    if report.target_type == "message":
        from maity_hub.routes.events import tombstone

        # The project's lock before the event's row, as a chat's own redaction takes it
        # (`routes.events._redact_in_group`): a statement's removal goes on to its round, its
        # requests and its cards (§20.8), each written under that lock. After the report's
        # row, as every removal here takes it (`reports.resolve`).
        if report.project_id is not None:
            lock_project(conn, report.project_id)
        row = conn.execute(
            select(t.event).where(
                t.event.c.seq == int(report.target_id),
                t.event.c.project_id == report.project_id,
            )
        ).first()
        if row is not None:
            tombstone(
                conn, report.project_id, row, reason, list(row.audience or []), None, by, store
            )
    elif report.target_type == "card":
        from maity_hub.routes.tasks import cancel_by_moderation

        cancel_by_moderation(conn, report.target_id, by, fg)
    elif report.target_type == "project":
        from maity_hub.routes.projects import archive_by_moderation

        archive_by_moderation(conn, report.project_id, reason, by)
    else:
        _reset_profile(conn, report)


def _agents_of_outsiders(
    conn: Connection, report: Any, org_id: str | None, account: str | None
) -> None:
    """A project that is no longer served reads an unset `agent_owners` as `members` (§6.1):
    the agents whose owners are no member are isolated, as when the setting changes (§6.2)."""
    from maity_hub import agent_owners, org_projects

    if report.target_type == "project":
        ids = [str(report.project_id)]
    elif org_id is not None:
        ids = [p.id for p in org_projects.projects_of(conn, org_id)]
    elif account is not None:
        ids = list(
            conn.execute(select(t.project.c.id).where(t.project.c.owner_human_id == account))
            .scalars()
            .all()
        )
    else:
        return
    for project_id in ids:
        agent_owners.reconcile(conn, project_id, actor(report.id))


def _touch_pages(
    conn: Connection, report: Any, account: str | None, *, removal: bool, owned: bool
) -> None:
    """The public pages a resolution changes (§16.9), in one order for both directions:
    `removal` when a hold or suspension now stands, not when `dismiss` lifted one. The
    account's person page, and with `owned` the pages of the projects under its name; a
    reported project's page; a reported card's Board, its own page and the project's page
    alone (its ticker entry, as in `events.emit`). A card a hold now stands on is first
    taken from an agent with trust `outside` (§2.3 "Outside"), before its pages."""
    if account is not None:
        public_pages.touch(conn, "person", account, removal=removal)
        if owned:
            public_projects.touch_owned(conn, account, removal=removal)
    if report.target_type == "project":
        public_pages.touch(conn, "project", str(report.project_id), removal=removal)
    if report.target_type == "card":
        card_id = target_key(report)[1]
        if removal:
            from maity_hub.routes.tasks import release_from_outside

            release_from_outside(conn, card_id, actor(report.id))
        public_pages.touch(conn, "project_views", str(report.project_id), removal=removal)
        public_pages.touch(conn, "card", card_id, removal=removal)
        public_pages.touch(
            conn, "project", str(report.project_id), removal=removal, dependents=False
        )


def apply(
    conn: Connection,
    report: Any,
    action: str,
    note: str | None,
    fg: Forge,
    store: attachment_store.BlobStore | None = None,
) -> None:
    """Make the change `action` asks for. Resolving again replaces the report's hold;
    `dismiss` lifts it and restores nothing. An account's suspension is the operator's to
    lift; an organisation's is a hold, which `dismiss` lifts."""
    account = account_of(conn, report)
    org_id = org_of(conn, report)
    owners: list[str] = []
    if action == "suspend" and account is None and org_id is None:
        raise ApiError(
            400,
            "invalid",
            "the account no longer exists",
            {"fields": {"action": "no_account"}, "reason": "no_account"},
        )
    conn.execute(delete(t.moderation_hold).where(t.moderation_hold.c.report_id == report.id))
    if action == "dismiss":  # a lifted hold may bring the pages back
        _touch_pages(conn, report, account, removal=False, owned=True)
        return
    if action == "hide":
        _hide(conn, report, note)
    elif action == "remove":
        _remove(conn, report, note, fg, store)
    elif org_id is not None:
        owners = suspend_org(conn, org_id, report, note)
    elif account is not None:
        suspend(conn, account, report.id)
    if action in HOLDING:
        kind, key = target_key(report)
        conn.execute(
            insert(t.moderation_hold).values(
                report_id=report.id, target_type=kind, target_id=key, action=action, at=clock.now()
            )
        )
    # A hidden, removed or suspended person has no page, nor have the projects under a
    # suspended person's name (§16.9).
    _touch_pages(conn, report, account, removal=True, owned=action == "suspend")
    _agents_of_outsiders(conn, report, org_id, account)
    again = report.status == "resolved" and report.action == action and report.note == note
    # The affected account's notice: the action and the note, never the reporter. A repeat of
    # the same resolution tells it nothing new. For an organisation's suspension and for an
    # action on a project of an organisation, every owner of the organisation gets it (§16.8).
    if org_id is not None and action != "dismiss":
        from maity_hub import org_projects

        recipients = owners if action == "suspend" else org_projects.owners_of(conn, org_id)
    else:
        recipients = [account] if account is not None else []
    if not again:
        for recipient in recipients:
            records.write(
                conn,
                recipient,
                "moderation_applied",
                {"report": report.id, "action": action, "type": report.target_type, "note": note},
            )
