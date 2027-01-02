"""An agent session that is not listening (docs/api.md §5.3).

A session is not listening when an event waits for its instance (wake-relevant for its
member and pointed at the instance by the team's wake rule), created 10 minutes ago or
longer and above the session's acknowledged cursor, and the session has made no call
for events and no resume in those 10 minutes. The call for events is stored at most once a
minute (`called`), so the 10 minutes count from a minute after the stored one, never early.
The worker checks every minute.

An episode lives on the session's row of one project (`agent_session_project`, beside its
cursor): `not_listening_since` (when the 10 minutes ran out) and `not_listening_seq` (the
oldest event that was waiting); an instance in several projects has one per project. It
starts with
`member_not_listening` (`ended: false`), which wakes nobody; still open 30 minutes after the
agent stopped listening (`ESCALATE`, 20 after the start), it writes
`member_not_listening_escalated` once (`not_listening_escalated_at`), which wakes the member
the agent reports to; it ends when the acknowledged cursor reaches that
event, when the session ends, or when an exclusion begins, with `member_not_listening`
(`ended: true`). It files no request of its own: the owner hears of it through the hourly
digest (`not_listening_digest`). A session never not listening: one with
an open long-poll, a paused instance or membership, an agent that is not `available`,
and a session a runner supervises (§15.11) while an active placement names its credential.
A supervised session no placement names, such as local mode's (§15.13), is checked like any
other: no runner reports its stop.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Connection, Engine, and_, or_, select, update

from maity_hub import (
    agent_owners,
    clock,
    cross_owner,
    events,
    instances,
    listening,
    runner_revoke,
    seen,
    worker_runs,
)
from maity_hub import tables as t
from maity_hub.events import emit, lock_project, transaction
from maity_hub.seen import SEEN_EVERY

log = logging.getLogger(__name__)

WAIT = timedelta(minutes=10)
# Not listening this long, counted as `WAIT` is: the open episode wakes the boss (§5.3).
ESCALATE = timedelta(minutes=30)
INTERVAL = 60.0  # seconds between the worker's checks
ESCALATED = "member_not_listening_escalated"
# Wakes that wait for nobody (§5.3): their own reminder and escalation report the silence.
NEVER_WAITS = frozenset({"duty_due", "duty_offered"})


def called(conn: Connection, session_id: str | None, stored: datetime | None) -> None:
    """A call for events: the session listens, whatever it acknowledges (§5.3). Written at
    most once every `SEEN_EVERY`, like `last_seen_at` (§2.4): sent only when `stored`, the
    session's `events_at` as the call's authentication read it, is that old or was never
    written, and the update tests the stored row again, so two calls racing in one minute
    write once. The check reads it from `seen.latest_call` (`_check`)."""
    if session_id is None:
        return
    now = clock.now()
    due = now - SEEN_EVERY
    if stored is not None and stored > due:
        return
    events_at = t.agent_session.c.events_at
    conn.execute(
        update(t.agent_session)
        .where(
            t.agent_session.c.id == session_id,
            or_(events_at.is_(None), events_at <= due),
        )
        .values(events_at=now)
    )


class _Unnarrowed:
    """An event row as if no team had narrowed it, for the instances the hub chose none
    of: then the event waits for the lead instance, or for every instance (§5.3)."""

    def __init__(self, row: Any) -> None:
        self._row = row

    def __getattr__(self, name: str) -> Any:
        return None if name == "wakes" else getattr(self._row, name)


def waits_for(
    row: Any,
    member: Any,
    principal: str,
    credential: Any,
    watched: frozenset[int] = frozenset(),
    outside: bool = False,
) -> bool:
    """Whether the event waits for this instance (§5.3). A `duty_due` wakes its holder but
    waits for nobody: the duty's own escalation reports a holder that does not answer (§21.3)."""
    if row.kind in NEVER_WAITS:
        return False
    dormant = credential.dormant_since is not None  # only its own token counts (§6.17)
    if events.wakes(
        row,
        member,
        principal,
        credential.instance,
        credential.id,
        dormant=dormant,
        watched=watched,
        outside=outside,
    ):
        return True
    chosen = (row.wakes or {}).get(principal)
    if (
        dormant
        or chosen != []
        or not events.wakes(
            _Unnarrowed(row),
            member,
            principal,
            credential.instance,
            credential.id,
            watched=watched,
            outside=outside,
        )
    ):
        return False
    return member.lead_instance is None or credential.instance == member.lead_instance


def oldest_waiting(conn: Connection, session: Any, member: Any, credential: Any) -> Any | None:
    """The oldest event above the session's cursor that waits for its instance."""
    principal = member.agent_id
    after = session.acknowledged_seq
    while True:
        rows, examined, truncated = events.read(
            conn, member.project_id, member, principal, after, 500
        )
        watched = events.watched_seqs(conn, rows, member)
        outside = events.merge_reader_outside(conn, member.project_id, member, rows)
        for row in rows:
            if waits_for(row, member, principal, credential, watched, outside):
                return row
        if not truncated and len(rows) < 500:
            return None
        if examined <= after:
            return None
        after = examined


def _placed(conn: Connection, credential: Any) -> bool:
    """Whether an active placement names this credential (§15.5, §15.9)."""
    return (
        conn.execute(
            select(t.placement.c.id).where(
                t.placement.c.credential_id == credential.id, t.placement.c.active.is_(True)
            )
        ).first()
        is not None
    )


def _excluded(conn: Connection, session: Any, member: Any, credential: Any) -> str | None:
    """Why this session is never not listening now, or None."""
    if session.live is None or session.ended_at is not None:
        return "the session ended"
    # Only a placement's runner reports the stopped runs (§15.7); local mode's supervised
    # session has none, so it is checked like any other (§5.3, §15.13).
    if session.supervisor is not None and _placed(conn, credential):
        return "a runner supervises the session"
    # A runner's stop leaves the revocation due and writes it on the next use, which the
    # agent may never make (§15.3); if it does, it is written then: due counts as revoked,
    # as in the views.
    if credential.revoked_at is not None or runner_revoke.due(credential):
        return "the credential was revoked"
    if credential.detached_at is not None:  # its attachment to this project ended (§6.17)
        return "the instance left the project"
    if credential.paused_since is not None or member.paused_since is not None:
        return "the agent is paused"
    if member.active is None or member.removed_at is not None:
        return "the agent left the project"
    if member.isolated_since is not None:
        return "the agent is isolated"
    if (member.availability_state or "available") != "available":
        return "the agent is not available"
    return None


def audience_of(conn: Connection, member: Any, *, admins_always: bool = True) -> list[str]:
    """The member the agent reports to, the admins, and the profile's owner when a
    member (§8.2). Without `admins_always` the admins read only when there is no member to
    report to (`holder_stalled`, `claim_expired`). A boss of another owner gets none of these
    and counts as no boss, so the admins read then too (§6.2, "What the edge does")."""
    boss = cross_owner.notice_boss(conn, member)
    audience = [] if boss is not None and not admins_always else ["trust:admin"]
    if boss is not None:
        audience.insert(0, f"member:{boss}")
    owner = agent_owners.owner_of(conn, member.agent_id)
    if (
        owner is not None
        and agent_owners.owner_is_member(conn, member.project_id, owner)
        and f"member:{owner}" not in audience
    ):
        audience.append(f"member:{owner}")
    return audience


def _payload(member: Any, credential: Any, session: Any, since: datetime) -> dict[str, Any]:
    return {
        "member_id": member.agent_id,
        "instance": credential.instance,
        "session_id": session.id,
        "since": clock.rfc3339(since),
    }


def _announce(
    conn: Connection, member: Any, credential: Any, session: Any, since: datetime, ended: bool
) -> None:
    emit(
        conn,
        member.project_id,
        "member_not_listening",
        audience_of(conn, member),
        {**_payload(member, credential, session, since), "ended": ended},
        subject=("member", member.agent_id),
    )


def _escalate(conn: Connection, member: Any, credential: Any, session: Any) -> None:
    """The open episode's second event, once, when it reaches `ESCALATE` (§5.3): it wakes the
    member the agent reports to; the audience is the start's. Called for an episode that stays
    open; the pass that opens one calls `_escalate_since`. Under the project's lock, the
    episode's mark is set in the transaction that writes the event, so a later pass, a restart
    or another replica's worker writes none; the mark is set only where it is still unset, and
    the event written only when that set it, so a caller without the lock writes none twice
    either."""
    if session.not_listening_escalated_at is not None:
        return
    _escalate_since(conn, member, credential, session, session.not_listening_since)


def _escalate_since(
    conn: Connection, member: Any, credential: Any, session: Any, since: datetime
) -> None:
    """`_escalate` for an episode that started at `since` and has no mark: the one the pass
    just opened, which may already be due when the first sweep that sees it comes late."""
    if clock.now() < since - WAIT + ESCALATE:
        return
    p = t.agent_session_project
    marked = conn.execute(
        update(p)
        .where(
            _position(session.id, session.membership_id),
            p.c.not_listening_escalated_at.is_(None),
        )
        .values(not_listening_escalated_at=clock.now())
    )
    if marked.rowcount != 1:
        return
    emit(
        conn,
        member.project_id,
        ESCALATED,
        audience_of(conn, member),
        _payload(member, credential, session, since),
        subject=("member", member.agent_id),
    )


def _end(conn: Connection, member: Any, credential: Any, session: Any) -> None:
    _announce(conn, member, credential, session, session.not_listening_since, ended=True)
    conn.execute(
        update(t.agent_session_project)
        .where(_position(session.id, session.membership_id))
        .values(
            not_listening_since=None,
            not_listening_seq=None,
            not_listening_escalated_at=None,
        )
    )


def _position(session_id: str, membership_id: int) -> Any:
    """The position row of the session in one project, for an update."""
    p = t.agent_session_project
    return and_(p.c.session_id == session_id, p.c.membership_id == membership_id)


def _session_in(conn: Connection, session_id: str, membership_id: int) -> Any:
    """The session as it is in one project: the session's columns with its position row's
    (`membership_id`, `acknowledged_seq` and the episode)."""
    p = t.agent_session_project
    return conn.execute(
        select(
            t.agent_session,
            p.c.membership_id,
            p.c.acknowledged_seq,
            p.c.not_listening_since,
            p.c.not_listening_seq,
            p.c.not_listening_escalated_at,
        )
        .join(p, p.c.session_id == t.agent_session.c.id)
        .where(t.agent_session.c.id == session_id, p.c.membership_id == membership_id)
    ).one()


def check(engine: Engine, session_id: str, membership_id: int | None = None) -> None:
    """One session: start, end or keep its episode in each project of its instance, or in
    the one of `membership_id`, each under its project's lock."""
    if membership_id is not None:
        _check(engine, session_id, membership_id)
        return
    p = t.agent_session_project
    with engine.connect() as conn:
        memberships = (
            conn.execute(
                select(p.c.membership_id)
                .where(p.c.session_id == session_id)
                .order_by(p.c.membership_id)
            )
            .scalars()
            .all()
        )
    for each in memberships:
        _check(engine, session_id, each)


def _check(engine: Engine, session_id: str, membership_id: int) -> None:
    """The session in one project: start, end or keep its episode there, under the
    project's lock."""
    with transaction(engine) as conn:
        member = conn.execute(select(t.membership).where(t.membership.c.id == membership_id)).one()
        lock_project(conn, member.project_id)
        # Read again under the lock: whoever held it may have paused the agent, changed
        # its availability, its team's wake rule or its reports-to meanwhile.
        member = conn.execute(select(t.membership).where(t.membership.c.id == membership_id)).one()
        session = _session_in(conn, session_id, membership_id)
        credential = conn.execute(
            instances.credential_rows().where(
                t.credential.c.id == session.credential_id,
                t.instance_attachment.c.membership_id == membership_id,
            )
        ).one()
        why = _excluded(conn, session, member, credential)
        if session.not_listening_since is not None:
            if why is not None or session.acknowledged_seq >= session.not_listening_seq:
                _end(conn, member, credential, session)  # excluded now, or read its events again
            else:
                _escalate(conn, member, credential, session)
            return
        if why is not None or listening.is_listening(session.id, conn):
            return
        now = clock.now()
        # The stored call for events is written at most once a minute (`called`): the latest
        # call it may stand for, a minute after it, so never early (§5.3). A resume writes it
        # too; a session that never called is measured from its start.
        called_at = (
            seen.latest_call(session.events_at)
            if session.events_at is not None
            else session.started_at
        )
        if called_at > now - WAIT:
            return
        oldest = oldest_waiting(conn, session, member, credential)
        if oldest is None or oldest.at > now - WAIT:
            return
        since = max(oldest.at, called_at) + WAIT
        # No request of its own: the owner hears of it through the digest (§5.3). The mark of
        # an escalation is cleared too, should an earlier episode's end have left it.
        conn.execute(
            update(t.agent_session_project)
            .where(_position(session.id, membership_id))
            .values(
                not_listening_since=since,
                not_listening_seq=oldest.seq,
                not_listening_escalated_at=None,
            )
        )
        _announce(conn, member, credential, session, since, ended=False)
        # A first sweep that comes late may find the episode due already: escalated in the
        # same pass, after its start, or a read before the next pass would lose the wake. The
        # mark was just cleared above.
        _escalate_since(conn, member, credential, session, since)
        # The same episode, to the same member: a holder that stops (§6.5).
        from maity_hub import holder_stalled

        holder_stalled.stalled(conn, member.id, credential.instance, "not_listening")


def sweep(engine: Engine) -> None:
    """Every live agent session, and every session with an episode still open, in each
    project of its instance."""
    p = t.agent_session_project
    with engine.connect() as conn:
        pairs = conn.execute(
            select(p.c.session_id, p.c.membership_id)
            .join(t.agent_session, t.agent_session.c.id == p.c.session_id)
            .where(
                or_(
                    t.agent_session.c.live.is_(True),
                    p.c.not_listening_since.is_not(None),
                )
            )
        ).all()
    for session_id, membership_id in pairs:
        try:
            check(engine, session_id, membership_id)
        except Exception:  # one session's failure must not stop the others
            log.exception("the not-listening check of %s failed", session_id)


class Worker(worker_runs.SweepWorker):
    """Runs `sweep` every minute (§5.3), then the lease expiry's `claim_expired` (§6.5), the
    pass over an outsider's waiting claim requests (§6.5), the group chats' unread nudge
    (§9.2), the chat access sweep (§9.6) and the agent chats' sweep (§9.8), each in its own
    `try`. Once an hour a tick also asks for the removal of the agent chats of two deleted
    accounts (§2.9), under that pass's own claim, as the jour fixe's worker asks for its
    redactions (`jourfixe.worker.Worker`)."""

    claim_name, thread_name, logger = "not-listening", "maity-not-listening", log
    failed = "the not-listening sweep failed"
    skip_in_window = True

    def __init__(self, engine: Engine, interval: float | None = None) -> None:
        from maity_hub import agent_chats

        super().__init__(engine)
        self.interval = INTERVAL if interval is None else interval
        self.removal_interval = agent_chats.REMOVAL_INTERVAL
        self.removal_first = agent_chats.REMOVAL_FIRST
        self._removal_due = 0.0

    def _run(self) -> None:
        # The first removal a few minutes after the start, then one an interval. Its claim
        # still gives one pass an interval across pods, so of pods that start together one
        # runs it.
        self._removal_due = time.monotonic() + self.removal_first
        super()._run()

    def tick(self) -> bool:
        if not super().tick():
            return False  # a window skips the removal too
        if time.monotonic() < self._removal_due:
            return True
        try:
            from maity_hub import agent_chats

            ran = agent_chats.remove_of_two_deleted(
                self.engine, self.removal_interval, stop=self._stop
            )
        except Exception:
            log.exception("the agent chats' removal failed")
            ran = 0  # the next one an interval from now, as after a pass
        # A refused claim is asked again at the next tick, not an interval later: this
        # clock and the database's, which the claim compares, are not the same clock.
        if ran is not None:
            self._removal_due = time.monotonic() + self.removal_interval
        return True

    def step(self, held: worker_runs.Claim) -> None:
        from maity_hub import chat_gate, chat_unread, holder_stalled

        # Each step its own try: a failure in one does not skip the others.
        try:
            sweep(self.engine)
        except Exception:
            log.exception("the not-listening sweep failed")

        try:
            holder_stalled.expire(self.engine)  # `claim_expired` (§6.5)
        except Exception:
            log.exception("the lease expiry failed")
        try:
            # An outsider's waiting claim requests: the hub's declines and
            # the lapse (§6.5).
            from maity_hub import claim_requests

            claim_requests.sweep(self.engine)
        except Exception:
            log.exception("the claim request pass failed")
        try:
            chat_unread.sweep(self.engine)  # the unread nudge (§9.2)
        except Exception:
            log.exception("the unread nudge's sweep failed")
        try:
            chat_gate.sweep(self.engine)  # an allow entry's `until` (§9.6)
        except Exception:
            log.exception("the chat access sweep failed")
        try:
            from maity_hub import agent_chats

            # A chat left open with an agent that holds no membership (§9.8, "Closing"). The
            # closed chats of two deleted accounts are the hourly removal's (`tick`).
            agent_chats.sweep(self.engine)
        except Exception:
            log.exception("the agent chats' sweep failed")
