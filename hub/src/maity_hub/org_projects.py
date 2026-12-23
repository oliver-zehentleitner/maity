"""The projects an organisation owns, and its owners in them (docs/api.md §6.26,
"Organisation owners in its projects").

The hub keeps every owner of an organisation a member with trust `owner` of every project the
organisation owns, archived ones included:

- an owner who is no member joins (`member_joined`, trust `owner`): the membership is marked
  `org_keep = 'created'`, and ends as a removal does when they stop being an owner;
- an owner who is a member with a lower trust is raised to `owner` (`member_updated`, `changed:
  ["trust"]`): `org_keep = 'raised'` with the earlier trust in `org_keep_trust`, which they
  return to; a human proxy (a proxy is an agent, and a human holds the role only from before
  that rule) becomes a coder in the same change (`changed: ["role", "role_base", "trust"]`)
  and stays one on the return, with the earlier trust;
- an owner who holds trust `owner` already keeps it, and nothing is marked.

All of it runs under the organisation's row lock (`orgs.lock`), taken before any project's, in
the transaction of the change that made someone an owner, ended their ownership, or moved a
project in or out.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlalchemy import Connection, select, update

from maity_hub import clock, restricted, start_tabs, wakeups
from maity_hub import tables as t
from maity_hub.chunks import chunks
from maity_hub.events import Actor, emit, lock_project, lock_projects, newest_seq
from maity_hub.member_views import member_view

HUB = Actor(None)  # the events name no actor: the hub's own change
BROADCAST = ["all"]


def projects_of(conn: Connection, org_id: str) -> list[Any]:
    """Every project the organisation owns, archived ones included, in a stable order."""
    return list(
        conn.execute(
            select(t.project).where(t.project.c.owner_org_id == org_id).order_by(t.project.c.id)
        ).all()
    )


def owners_of(conn: Connection, org_id: str) -> list[str]:
    return list(
        conn.execute(
            select(t.org_member.c.human_id)
            .where(t.org_member.c.org_id == org_id, t.org_member.c.role == "owner")
            .order_by(t.org_member.c.human_id)
        ).scalars()
    )


def _membership(conn: Connection, project_id: str, human_id: str) -> Any:
    return conn.execute(
        select(t.membership).where(
            t.membership.c.project_id == project_id,
            t.membership.c.human_id == human_id,
            t.membership.c.active.is_(True),
        )
    ).first()


def lock_people(conn: Connection, project_ids: Iterable[str], incoming: Iterable[str]) -> None:
    """The human rows a change over the projects may lock, all of them up front in ascending
    order of their ids, after the caller's project locks: the owners it brings in (their
    start tabs, `start_tabs.membership_made`) and every human member of the projects (the
    owners told of a raise, `Raises`, and those the restricted-access notice reaches). Each
    later lock of one of them is one the transaction holds already, so two changes over
    overlapping people never wait on each other in opposite orders."""
    from maity_hub.notifications import records

    m = t.membership.c
    people = set(incoming)
    for part in chunks(sorted(set(project_ids))):
        people.update(
            conn.execute(
                select(m.human_id).where(
                    m.project_id.in_(part), m.active.is_(True), m.human_id.is_not(None)
                )
            ).scalars()
        )
    records.lock_humans(conn, people)


class Raises:
    """The raises a change made, told to the projects' other owners only once every project
    of the change is done (§18.1, `_told`): `records.write` locks each recipient's human row,
    and the hub locks projects before humans, so a change over several projects
    (`keep_in_all`) locks them all up front, then every human it may lock in one ascending
    order (`lock_people`: the incoming owners' start tabs are locked as early as the
    recipients), and writes the records after, sorted by human
    (`security_events.write_raises`). Within one project (`moved`) every owner it gains is
    a member with trust `owner` before any is told: each raise reaches the others too,
    whatever the order of their ids."""

    def __init__(self) -> None:
        self.made: list[tuple[str, int, str | None, str]] = []

    def add(self, project: Any, membership_id: int, old: str | None, by: str | None) -> None:
        # Without `by` (a project created in the organisation or moved there by the hub's own
        # step) nobody is told: the owners come with the project, no one raised them.
        if by is not None:
            self.made.append((project.id, membership_id, old, by))

    def tell(self, conn: Connection) -> None:
        from maity_hub.notifications import security_events

        told: list[tuple[str, dict[str, Any]]] = []
        for project_id, membership_id, old, by in self.made:
            row = conn.execute(select(t.membership).where(t.membership.c.id == membership_id)).one()
            told += security_events.trust_raised_records(conn, project_id, row, old, [by])
        self.made = []
        security_events.write_raises(conn, told)


def keep_owner(
    conn: Connection,
    project: Any,
    human_id: str,
    by: str | None = None,
    *,
    raised_by: str | None = None,
    raises: Raises | None = None,
) -> None:
    """Make `human_id`, an owner of the project's organisation, a member with trust `owner`.
    `by`: the human whose call made it, named when it lets them into the project's
    restricted-access set (§6.1, §6.4); the owner themselves when not given. `raised_by`:
    who made them an owner, for the project's other owners (§18.1, `Raises`), when that is not
    `by` (an organisation invitation, accepted by the invited human, sent by its inviter).
    `raises`: where the raise waits to be told, by the caller once every project is done;
    without it, told here."""
    raised_by = raised_by or by
    lock_project(conn, project.id)
    found = _membership(conn, project.id, human_id)
    now = clock.now()
    in_set_before = restricted.snapshot(conn, project.id)
    if found is None:
        made = conn.execute(
            t.membership.insert().values(
                project_id=project.id,
                human_id=human_id,
                trust="owner",
                role="coder",
                role_base="coder",
                areas=["/"],
                capabilities=[],
                joined_at=now,
                joined_seq=newest_seq(conn, project.id),
                last_seen_at=now,
                org_keep="created",
            )
        )
        key = made.inserted_primary_key
        assert key is not None
        # It opens as the last tab and is no star any more (§5.1): one lock of their row.
        start_tabs.membership_made(conn, human_id, project.id)
        row = conn.execute(select(t.membership).where(t.membership.c.id == int(key[0]))).one()
        emit(
            conn,
            project.id,
            "member_joined",
            BROADCAST,
            member_view(conn, row),
            actor=HUB,
            subject=("member", human_id),
        )
        _entered(conn, project, in_set_before, "joined", by or human_id)
        _told(conn, project, row.id, None, raised_by, raises)
        from maity_hub import invitations

        # A member now: their open invitations by handle to it end (§3.4).
        invitations.joined(conn, project.id, human_id, HUB)
        return
    if found.trust == "owner":
        return  # their own ownership, or one the hub keeps already
    from maity_hub import cards

    # A signature that stopped counting before the raise goes first, so that the raise
    # never brings it back (§6.4), as in the members PATCH.
    cards.drop_signatures(conn, project.id, human_id, HUB)
    values: dict[str, Any] = {"trust": "owner", "org_keep": "raised", "org_keep_trust": found.trust}
    recast = found.role_base == "proxy"
    if recast:
        # A proxy is an agent (§2.3): a human who holds the role from before the rule becomes
        # a coder, the role a creator gets, and stays one when the link ends (only the trust
        # comes back, `release_owner`).
        values |= {"role": "coder", "role_base": "coder"}
    conn.execute(update(t.membership).where(t.membership.c.id == found.id).values(**values))
    if recast:
        _role_changed(conn, project, found.id)
    _announce(conn, project, found.id, human_id, sorted({"trust", "role", "role_base"} & {*values}))
    _entered(conn, project, in_set_before, "trust_raised", by or human_id)
    _told(conn, project, found.id, found.trust, raised_by, raises)


def _role_changed(conn: Connection, project: Any, membership_id: int) -> None:
    """The hooks the members PATCH runs on a human's role change (`apply_patch`): the held
    guide or role briefing ends (§6.28), a signature or seat the new role may not hold goes
    (§6.4, §2.3); the rules bump is the announcement's (`_announce`)."""
    from maity_hub import briefing_firewall, cards, seats

    briefing_firewall.release(conn, membership_id, HUB, layers=briefing_firewall.ROLE_LAYERS)
    row = conn.execute(select(t.membership).where(t.membership.c.id == membership_id)).one()
    cards.drop_signatures(conn, project.id, row.human_id, HUB)
    seats.demoted(conn, project.id, row, HUB)


def _told(
    conn: Connection,
    project: Any,
    membership_id: int,
    old: str | None,
    by: str | None,
    raises: Raises | None,
) -> None:
    """A human made an owner of the project because someone made them an owner of its
    organisation, or moved the project there (`by`), is told to the project's other owners
    (§18.1): at once for one project alone, else by the caller once all are done (`Raises`)."""
    if raises is not None:
        raises.add(project, membership_id, old, by)
        return
    alone = Raises()
    alone.add(project, membership_id, old, by)
    alone.tell(conn)


def _entered(conn: Connection, project: Any, before: set[int], cause: str, by: str) -> None:
    restricted.entered(conn, project.id, before, cause, restricted.human_person(conn, by), HUB)


def release_owner(conn: Connection, project: Any, human_id: str) -> None:
    """`human_id` is no owner of the project's organisation any more: the membership the hub
    created ends as a removal does, one it raised returns to its earlier trust, and one
    that held trust `owner` of its own stays."""
    lock_project(conn, project.id)  # first, then read, as `keep_owner` does
    found = _membership(conn, project.id, human_id)
    if found is None or found.org_keep is None:
        return
    if found.org_keep == "created":
        from maity_hub.routes.members import Change, apply_remove

        apply_remove(conn, Change(project, HUB, human_id, human_id, None, None), found)
        return
    conn.execute(
        update(t.membership)
        .where(t.membership.c.id == found.id)
        .values(org_keep=None, org_keep_trust=None)
    )
    from maity_hub.routes.members import Change, apply_patch

    # The earlier trust comes back as any trust change does (§6.2): through the members
    # PATCH's own step, so every hook of a lowering runs (signatures, rules, a manager's
    # rights, a guest's claims), not a column written past them.
    target = conn.execute(select(t.membership).where(t.membership.c.id == found.id)).one()
    change = Change(project, HUB, human_id, human_id, None, None)
    apply_patch(conn, change, target, {"trust": found.org_keep_trust}, (False, None))


def _announce(
    conn: Connection, project: Any, membership_id: int, human_id: str, changed: list[str]
) -> None:
    """`member_updated` for a raise; with a role change it is a rules bump, as in the members
    PATCH: the member's role brief is part of the rules (§6.9)."""
    row = conn.execute(select(t.membership).where(t.membership.c.id == membership_id)).one()
    view = {**member_view(conn, row), "changed": changed}
    if "role" in changed:
        from maity_hub import rules

        rules.bump(
            conn,
            project,
            "member_updated",
            BROADCAST,
            view,
            actor=HUB,
            subject=("member", human_id),
        )
        return
    emit(
        conn,
        project.id,
        "member_updated",
        BROADCAST,
        view,
        actor=HUB,
        subject=("member", human_id),
    )


def keep_in_all(
    conn: Connection,
    org_id: str,
    human_id: str,
    by: str | None = None,
    *,
    raised_by: str | None = None,
) -> None:
    """A human became an owner of the organisation: every project it owns now. `by`: who
    promoted them, the human themselves for an invitation's `go` (§6.4); `raised_by`: the
    invitation's sender, who is told nothing and whose raise the other owners hear of (§18.1).
    Every project is locked before any human's row, the raises told after (`Raises`)."""
    projects = projects_of(conn, org_id)
    lock_projects(conn, (p.id for p in projects))
    lock_people(conn, (p.id for p in projects), [human_id])
    raises = Raises()
    for project in projects:
        keep_owner(conn, project, human_id, by, raised_by=raised_by, raises=raises)
    raises.tell(conn)


def release_in_all(conn: Connection, org_id: str, human_id: str) -> None:
    """A human stopped being an owner of the organisation: every project it owns."""
    for project in projects_of(conn, org_id):
        release_owner(conn, project, human_id)
        forget_confirmation(conn, project, human_id)


def forget_confirmation(conn: Connection, project: Any, human_id: str) -> None:
    """The repository confirmation of `human_id`, who stops being an owner of the project's
    organisation, ends with their grants (§11.4): another owner confirms again. The `UPDATE`
    names the owner again because `project` may be older than the row: a confirmation that
    another owner made since is theirs and stays. Nothing read with the ended grants is
    answered after it: the project's reads are forgotten, now and again after the commit."""
    if project.repository_confirmed_by != human_id:
        return
    lock_project(conn, project.id)
    ended = conn.execute(
        update(t.project)
        .where(t.project.c.id == project.id, t.project.c.repository_confirmed_by == human_id)
        .values(repository_owner_confirmed=False, repository_confirmed_by=None)
    ).rowcount
    if ended:
        wakeups.forget_repository_everywhere(conn, project.id)


def keep_all_owners(conn: Connection, org_id: str, project: Any) -> None:
    """A project was created in or moved into the organisation: every owner of it."""
    lock_project(conn, project.id)
    owners = owners_of(conn, org_id)
    lock_people(conn, [project.id], owners)
    for human_id in owners:
        keep_owner(conn, project, human_id)


def moved(
    conn: Connection,
    project: Any,
    sending: str | None,
    receiving: str | None,
    receiving_human: str | None,
    by: str | None = None,
) -> None:
    """A project moved from the namespace of `sending` (an organisation, or None for a human)
    to `receiving` (an organisation) or to `receiving_human`: the memberships the hub kept
    for the sending organisation's owners end, except for an owner of both organisations (only
    the reason changes) and for the receiving human, whose membership becomes an ordinary one
    that keeps trust `owner`; the receiving organisation's owners are made owners."""
    lost = [h for h in (owners_of(conn, sending) if sending else []) if h != receiving_human]
    gained = set(owners_of(conn, receiving)) if receiving else set()
    lock_project(conn, project.id)
    lock_people(conn, [project.id], gained)
    for human_id in lost:
        if human_id not in gained:
            release_owner(conn, project, human_id)
    if receiving_human is not None and sending is not None:
        conn.execute(
            update(t.membership)
            .where(
                t.membership.c.project_id == project.id,
                t.membership.c.human_id == receiving_human,
                t.membership.c.active.is_(True),
            )
            .values(org_keep=None, org_keep_trust=None)
        )
    raises = Raises()  # told once every owner it gains is one
    for human_id in sorted(gained):
        keep_owner(
            conn,
            project,
            human_id,
            by if (by or "").startswith("hum-") else None,
            raises=raises,
        )
    raises.tell(conn)
