"""Credential revocation: every path that revokes an agent or a runner credential ends here.

`revoke` is the one function every agent credential revocation passes (a leak, the
revoke routes, a replacement, a member's removal, a suspension, a runner's stop): it ends
the live session and the open waits, a revoked lead stops being lead, the holder that
stops is reported (§6.5) and a placement naming the credential stops (§15.5).
`revoke_runner_credential` does the same for a runner credential, with what the runner's
placements lose and the `runner_credential_revoked` event per attached project (§15.10).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from typing import Any

from sqlalchemy import Connection, select, update

from maity_hub import clock, environment, placements
from maity_hub import tables as t
from maity_hub.events import Actor, emit, lock_projects
from maity_hub.instances import live_attachments
from maity_hub.runners import attached_project_ids, human_actor


def projects_of(conn: Connection, credential_ids: Iterable[str]) -> set[str]:
    """The projects revoking these agent credentials writes in: each one an instance is
    attached to now (§6.17), its `holder_stalled`, its lead's end, its overlaps, and each one
    of an active placement that names one (§15.5), which stops."""
    ids = sorted(set(credential_ids))
    return attached_projects(conn, ids) | placement_projects(conn, ids)


def attached_projects(conn: Connection, credential_ids: Iterable[str]) -> set[str]:
    """The projects these agent credentials' instances are attached to now (§6.17)."""
    ids = sorted(set(credential_ids))
    if not ids:
        return set()
    return set(conn.execute(live_attachments(ids, t.membership.c.project_id)).scalars())


def placement_projects(conn: Connection, credential_ids: Iterable[str]) -> set[str]:
    """The projects of the active placements that name one of these credentials (§15.5)."""
    ids = sorted(set(credential_ids))
    if not ids:
        return set()
    return set(
        conn.execute(
            select(t.placement.c.project_id).where(
                t.placement.c.credential_id.in_(ids), t.placement.c.active.is_(True)
            )
        ).scalars()
    )


def _attached(conn: Connection, credential_id: str) -> list[Any]:
    """The instance's live attachments with their membership rows, in attach order: what the
    revocation's overlaps, lead's end and `holder_stalled` each need, read once, under the
    project locks (`revoke`). `attachment_id` and `attachment_instance` are the attachment's
    own columns; the rest is the membership's."""
    a = t.instance_attachment
    query = live_attachments(
        [credential_id],
        t.membership,
        a.c.id.label("attachment_id"),
        a.c.instance.label("attachment_instance"),
    )
    return list(conn.execute(query.order_by(a.c.id)).all())


def revoke(
    conn: Connection,
    credential_id: str,
    reason: str,
    by: str | None,
    *,
    holder_moves: bool = False,
    member_goes: bool = False,
    stops_placements: bool = True,
) -> bool:
    """Revoke a credential and end its live session; True when this call revoked it
    (a conditional UPDATE decides between two at once), False when it was revoked
    already. `holder_moves`: the caller moves or releases the instance's claims in the same
    transaction (a replacement, a member's removal), so no `holder_stalled` is said; it is
    the caller's word, never read from `reason`, which a revoking human writes freely.
    `member_goes`: the whole member is removed in the same transaction, so `member_removed`
    says the lead's end; also the caller's word, for the same reason.
    `stops_placements: False`: the revocation follows a clone the runner removed, whose
    placement rejoins at its next start instead of being stopped (§15.5).

    Every project it writes in is locked first, in the order of their ids, before any write
    (`projects_of`): a caller that writes in more projects took those, with these, in one
    such pass before calling this, and the locks taken again here are harmless."""
    lock_projects(conn, projects_of(conn, [credential_id]))
    # Read once under those locks, for the overlaps, the lead's end and `holder_stalled`: the
    # writes in between (the credential, its session, the overlaps) change no attachment and
    # no membership column this read holds.
    attached = _attached(conn, credential_id)
    now = clock.now()
    won = conn.execute(
        update(t.credential)
        .where(t.credential.c.id == credential_id, t.credential.c.revoked_at.is_(None))
        .values(revoked_at=now, revoked_by=by, revoked_reason=reason)
    ).rowcount
    ended = conn.execute(
        update(t.agent_session)
        .where(t.agent_session.c.credential_id == credential_id, t.agent_session.c.live.is_(True))
        .values(live=None, ended_at=now)
    ).rowcount
    if ended:
        # Every project the instance is attached to now, as `holder_stalled.revoked` gets
        # them (§6.17).
        for member in attached:
            environment.refresh(conn, member.project_id, member.id)
    _lead_revoked(conn, attached, announce=not member_goes)
    if won == 1:
        # Its open wait ends at once in this process; another replica's ends at its next
        # pass, which reads `revoked_at` (`routes/events`).
        from maity_hub import longpoll

        longpoll.registry.end_keys_after(conn, {credential_id})
    if won == 1:
        # An outsider's waiting claim request of this instance is declined `gone` (§6.5).
        from maity_hub import claim_requests

        claim_requests.instances_gone(conn, [(m.id, m.attachment_instance) for m in attached])
    if won == 1 and not holder_moves:  # a holder that stops (§6.5)
        from maity_hub import holder_stalled

        holder_stalled.revoked(
            conn, [(m.project_id, m.id, m.attachment_instance) for m in attached]
        )
    # Every path ends here (the leak, §10's revoke, member removal): a placement that
    # names the credential stops in the same transaction (§15.5).
    if stops_placements:
        placements.credential_revoked(conn, credential_id, by)
    return won == 1


# Where a revocation is told, read only once it is to be told: (project, agent, actor) per
# project, in the order they are told in.
Told = Callable[[], Iterable[tuple[str, str, Actor | None]]]


def tell_revoked(
    conn: Connection,
    project_id: str,
    agent_id: str,
    credential_id: str,
    reason: str,
    actor: Actor | None,
) -> None:
    """`credential_revoked` in one project, to the agent and the owners (§15.10): the one
    place its audience and payload are written for the four paths that use it (a runner's
    stop, a removed clone, a leak, the credential revoke route). Other senders (the caller's
    due revocation, moderation, joins and others) still write it themselves."""
    emit(
        conn,
        project_id,
        "credential_revoked",
        [f"member:{agent_id}", "trust:owner"],
        {"credential_id": credential_id, "reason": reason},
        actor=actor,
        subject=("credential", credential_id),
    )


def revoke_and_tell(
    conn: Connection,
    credential_id: str,
    reason: str,
    by: str | None,
    told: Told,
    *,
    tell_lost: bool = False,
    stops_placements: bool = True,
) -> bool:
    """`revoke`, then `credential_revoked` in each project `told` gives; returns whether this
    call revoked it. Told only when it won, unless `tell_lost`: the caller read the
    credential unrevoked itself before and tells either way (`routes/members`). `told` is
    called after the revocation, so what it reads is read as the callers always read it.
    Locks are the caller's and `revoke`'s, as without this helper."""
    won = revoke(conn, credential_id, reason, by, stops_placements=stops_placements)
    if won or tell_lost:
        for project_id, agent_id, actor in told():
            tell_revoked(conn, project_id, agent_id, credential_id, reason, actor)
    return won


def _lead_revoked(conn: Connection, attached: Sequence[Any], *, announce: bool) -> None:
    """A revoked lead stops being lead: `lead_instance: null`, `member_updated` (§6.17), in
    every membership the instance leads and is attached to now (`attached`, from `_attached`;
    a detach clears its lead there, §6.17). Not announced when the whole member is being
    removed: `member_removed` says it."""
    from maity_hub.member_views import member_view  # member_views reads the auth modules

    rows = sorted(
        (row for row in attached if row.lead_instance == row.attachment_instance),
        key=lambda row: row.id,
    )
    for row in rows:
        conn.execute(
            update(t.membership).where(t.membership.c.id == row.id).values(lead_instance=None)
        )
        if row.active and announce:
            member = conn.execute(select(t.membership).where(t.membership.c.id == row.id)).one()
            emit(
                conn,
                row.project_id,
                "member_updated",
                ["all"],
                {**member_view(conn, member), "changed": ["team"]},
                subject=("member", row.agent_id),
            )


def revoke_runner_credential(
    conn: Connection,
    credential_id: str,
    reason: str | None,
    by: str | None,
    applied: list[dict[str, Any]] | None = None,
    *,
    replaced: bool = False,
) -> bool:
    """Revoke a runner credential and end its live session; False when it was revoked
    already. What the runner's placements lose with it follows in the same transaction,
    so no caller has to remember it (`placements.runner_credential_gone`): its unused
    pickups end, and what was closing closes now unless `replaced`, a re-pair whose new
    credential takes over the same placements (§15.3). Every project the runner is
    attached to learns it from its own `runner_credential_revoked` (§15.10), with the
    rule `runner_revoke.apply` applied there (`keep` where nothing was applied: a leak's
    revocation keeps, §15.3) and the placements it stopped, which the runner is also
    told on its next call."""
    now = clock.now()
    by_project = {a["project_id"]: a for a in applied or []}
    revoked = conn.execute(
        update(t.runner_credential)
        .where(
            t.runner_credential.c.id == credential_id,
            t.runner_credential.c.revoked_at.is_(None),
        )
        .values(
            revoked_at=now, revoked_by=by, revoked_reason=reason, live=None, stopped=applied or []
        )
    ).rowcount
    if revoked != 1:
        return False
    conn.execute(
        update(t.runner_session)
        .where(
            t.runner_session.c.credential_id == credential_id,
            t.runner_session.c.live.is_(True),
        )
        .values(live=None, ended_at=now)
    )
    runner_id = conn.execute(
        select(t.runner_credential.c.runner_id).where(t.runner_credential.c.id == credential_id)
    ).scalar_one()
    for project_id in attached_project_ids(conn, runner_id):
        emit(
            conn,
            project_id,
            "runner_credential_revoked",
            ["trust:owner"],
            {
                "runner_id": runner_id,
                "credential_id": credential_id,
                "reason": reason,
                "on_runner_revoke": by_project.get(project_id, {}).get("rule", "keep"),
                "stopped": by_project.get(project_id, {}).get("stopped", []),
            },
            actor=human_actor(conn, project_id, by),
            subject=("runner", runner_id),
        )
    placements.runner_credential_gone(conn, runner_id, by, replaced=replaced)
    return True
