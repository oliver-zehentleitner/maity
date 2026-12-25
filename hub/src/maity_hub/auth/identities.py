"""Linked GitHub or GitLab identities of a human account (docs/api.md §2.11.5).

Linking adds a lasting way into the account, so starting a link flow needs a full session in
good standing, the password re-given in the last 10 minutes (§2.8.1's proof) and step-up
(§2.8.4). Unlinking needs a session in good standing and step-up, never leaves an account
without a way in (`last_sign_in_method`), ends no session, and checks the row count of its
conditional delete so only the call that removed the row records `identity_unlinked`.

A small table of unlinked identity ids (`sign_in_identity_unlinked`) lets a repeated DELETE
of the caller's own unlinked id answer 204 while an unknown or another account's id answers
`not_found` (hub/context/auth.md).
"""

from __future__ import annotations

from typing import Any, Literal

from sqlalchemy import Connection, delete, insert, select
from sqlalchemy.exc import IntegrityError

from maity_hub import clock, principal_locks, write_guard
from maity_hub import tables as t
from maity_hub.auth import oauth_providers as providers
from maity_hub.auth import second_factor, sessions, sign_in_settings
from maity_hub.auth.caller import Caller, session_alive
from maity_hub.config import Settings
from maity_hub.errors import ApiError, not_found, unauthenticated
from maity_hub.ids import new_id
from maity_hub.notifications import records

LinkOutcome = Literal["linked", "dead", "identity_linked", "provider_linked"]


def list_for(conn: Connection, human_id: str) -> list[dict[str, Any]]:
    """The human's linked sign-in identities, oldest link first (§2.11.5)."""
    rows = conn.execute(
        select(t.sign_in_identity)
        .where(t.sign_in_identity.c.human_id == human_id)
        .order_by(t.sign_in_identity.c.linked_at, t.sign_in_identity.c.id)
    ).all()
    return [
        {
            "id": row.id,
            "provider": row.provider,
            "label": sign_in_settings.LABELS[row.provider],
            "login": row.login,
            "linked_at": clock.rfc3339(row.linked_at),
            "last_used_at": (
                clock.rfc3339(row.last_used_at) if row.last_used_at is not None else None
            ),
        }
        for row in rows
    ]


def has_provider(conn: Connection, human_id: str, provider: str) -> bool:
    """Whether `human_id` already has an identity linked for `provider`."""
    found = conn.execute(
        select(t.sign_in_identity.c.id).where(
            t.sign_in_identity.c.human_id == human_id,
            t.sign_in_identity.c.provider == provider,
        )
    ).first()
    return found is not None


def require_link_proof(conn: Connection, hub: Settings, caller: Caller) -> Any:
    """§2.11.5: a full session in good standing, the password re-given in the last 10 minutes
    (§2.8.1's proof), and step-up (§2.8.4), checked in that order."""
    if caller.human_session is None:
        raise unauthenticated("this endpoint needs a dashboard session")
    row = conn.execute(
        select(t.human_session).where(t.human_session.c.id_hash == caller.human_session)
    ).one()
    human = conn.execute(select(t.human).where(t.human.c.id == row.human_id)).one()
    if not sessions.good_standing(row, account_status=human.account_status):
        raise sessions.not_in_good_standing(
            "only a session in good standing may link a sign-in provider"
        )
    second_factor.require_proof(conn, caller)
    second_factor.require_step_up(conn, hub, caller)
    return row


def require_unlink_proof(conn: Connection, hub: Settings, caller: Caller) -> None:
    """§2.11.5: a session in good standing and step-up (§2.8.4)."""
    if caller.human_session is None:
        raise unauthenticated("this endpoint needs a dashboard session")
    if not sessions.caller_in_good_standing(conn, caller):
        raise sessions.not_in_good_standing(
            "only a session in good standing may unlink a sign-in provider"
        )
    second_factor.require_step_up(conn, hub, caller)


def _conflict_kind(conn: Connection, human_id: str, identity: providers.Identity) -> LinkOutcome:
    """Which uniqueness rule stopped a link: the identity belongs to another account
    (`identity_linked`), or this account already has `provider` (`provider_linked`)."""
    col = t.sign_in_identity.c
    by_user = conn.execute(
        select(col.human_id).where(
            col.provider == identity.provider,
            col.provider_user_id == identity.user_id,
        )
    ).first()
    if by_user is not None:
        return "provider_linked" if by_user.human_id == human_id else "identity_linked"
    by_human = conn.execute(
        select(col.id).where(col.human_id == human_id, col.provider == identity.provider)
    ).first()
    if by_human is not None:
        return "provider_linked"
    return "identity_linked"


def link(
    conn: Connection,
    *,
    session_hash: str | None,
    identity: providers.Identity,
    ip: str,
    browser: str | None,
    os_name: str | None,
) -> LinkOutcome:
    """Complete a consumed `link` flow (§2.11.5): take the account lock, lock the starting
    session row (`FOR UPDATE`) to serialise with session revocation, re-check liveness and good
    standing from the locked current rows, insert the identity row (unique keys decide races),
    and write `identity_linked`."""
    if not session_hash:
        return "dead"
    owner = conn.execute(
        select(t.human_session.c.human_id).where(t.human_session.c.id_hash == session_hash)
    ).scalar()
    if owner is None:
        return "dead"
    write_guard.share(conn, owner)
    # Lock `human_session` before `human` so concurrent revocation (`sessions.end_where`
    # updates `human_session`, then `records.session_ended` locks `human`) serialises in
    # the same order and cannot race past our liveness check (hub/context/auth.md).
    sess = conn.execute(
        select(t.human_session).where(t.human_session.c.id_hash == session_hash).with_for_update()
    ).first()
    now = clock.now()
    if sess is None or sess.ended_at is not None or not session_alive(sess, now):
        return "dead"
    principal_locks.lock_human(conn, sess.human_id)
    human = conn.execute(select(t.human).where(t.human.c.id == sess.human_id)).one()
    if (
        human.deleted_at is not None
        or human.suspended_at is not None
        or not sessions.good_standing(sess, account_status=human.account_status)
    ):
        return "dead"
    col = t.sign_in_identity.c
    by_user = conn.execute(
        select(col.human_id).where(
            col.provider == identity.provider,
            col.provider_user_id == identity.user_id,
        )
    ).first()
    if by_user is not None:
        return "provider_linked" if by_user.human_id == human.id else "identity_linked"
    if has_provider(conn, human.id, identity.provider):
        return "provider_linked"
    try:
        with conn.begin_nested():
            conn.execute(
                insert(t.sign_in_identity).values(
                    id=new_id("sign_in_identity"),
                    human_id=human.id,
                    provider=identity.provider,
                    provider_user_id=identity.user_id,
                    login=identity.login,
                    linked_at=now,
                    last_used_at=None,
                )
            )
    except IntegrityError:
        return _conflict_kind(conn, human.id, identity)
    records.write(
        conn,
        human.id,
        "identity_linked",
        {
            "provider": identity.provider,
            "login": identity.login,
            "ip": ip,
            "browser": browser,
            "os": os_name,
        },
    )
    return "linked"


def unlink(
    conn: Connection,
    *,
    human_id: str,
    identity_id: str,
    ip: str,
    browser: str | None,
    os_name: str | None,
) -> None:
    """Unlink `identity_id` from `human_id` (§2.11.5): idempotent for the caller's own ids,
    `not_found` for any other, `last_sign_in_method` when removing it would leave no way in.
    Ends no session."""
    principal_locks.lock_human(conn, human_id)
    human = conn.execute(select(t.human).where(t.human.c.id == human_id)).one()
    own = conn.execute(
        select(t.sign_in_identity).where(t.sign_in_identity.c.human_id == human_id)
    ).all()
    target = next((row for row in own if row.id == identity_id), None)
    if target is None:
        previously = conn.execute(
            select(t.sign_in_identity_unlinked.c.id).where(
                t.sign_in_identity_unlinked.c.id == identity_id,
                t.sign_in_identity_unlinked.c.human_id == human_id,
            )
        ).first()
        if previously is not None:
            return
        raise not_found()
    if not second_factor.has_password(human) and len(own) <= 1:
        raise ApiError(
            403,
            "forbidden",
            "cannot unlink the last sign-in method",
            {"reason": "last_sign_in_method"},
        )
    done = conn.execute(
        delete(t.sign_in_identity).where(
            t.sign_in_identity.c.id == identity_id,
            t.sign_in_identity.c.human_id == human_id,
        )
    )
    if done.rowcount != 1:
        return  # vanished between read and write: only the remover writes the record
    conn.execute(
        insert(t.sign_in_identity_unlinked).values(
            id=identity_id,
            human_id=human_id,
            unlinked_at=clock.now(),
        )
    )
    records.write(
        conn,
        human_id,
        "identity_unlinked",
        {
            "provider": target.provider,
            "login": target.login,
            "ip": ip,
            "browser": browser,
            "os": os_name,
        },
    )
