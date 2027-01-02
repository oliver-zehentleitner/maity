"""Account records (docs/api.md §18.1, §2.6.5): audit records about one human's own
account, readable by that human alone, never events.

A record's number comes from the table's own sequence, taken while the human's row is
locked until commit, so one account never shows a number before every lower one, and
`at` never decreases along one account's records. Kept 90 days, then deleted by the hourly
sweep (`retention`), except an inbox record whose matter is still open.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import timedelta
from typing import Any

from sqlalchemy import Connection, func, insert, select

from maity_hub import clock, principal_locks, wakeups
from maity_hub import tables as t

KEPT = timedelta(days=90)
# A new sign-in: no bell item (§2.6.5, "A sign-in is no notification"), but the mail of the
# `security` kind, the session list and `sessions_rev` read it.
SIGN_IN = "session_created"
# The records that move `sessions_rev` (§18.2).
SESSION_RECORDS = (SIGN_IN, "session_ended")
# The human turned sign-in by mail or the password reset by mail back on (§18.4); `path` in
# its data names which.
MAIL_PATH_ON = "mail_path_enabled"
# The security events of a project (§18.1; `security_events`): `security` items mailed as
# notification mail by the `security` mode, counted against `max_per_hour` (§16.2).
PROJECT_SECURITY = (
    "credential_leaked",
    "trust_raised",
    "policy_changed_by_agent",
    "sandbox_unavailable",
)
# The records that are `security` items in the bell.
SECURITY = (
    *PROJECT_SECURITY,
    "email_address_changed",
    MAIL_PATH_ON,
    "second_factor_changed",
    "second_factor_failed",
    "forge_access_changed",
    "decision_model_changed",  # set, replaced, removed, or loosened by a PATCH (§11.9)
    "password_reset",  # a forgotten password reset by mail (§2.10)
    "password_changed",  # the password changed in the account (§2.1)
    "identity_linked",  # a GitHub or GitLab identity linked (§2.11.5)
    "identity_unlinked",  # a GitHub or GitLab identity unlinked (§2.11.5)
)
# The forge access changes that are a `security` item; the others are no notification: what
# was added, and a link on a forge organisation whose linking human the forge no longer
# reports as an owner of it (§11.4, written when the link becomes `not_admin`).
FORGE_ADDED = ("linked", "token_set")
# The changes of a forge write credential (`source: write_credential`, §11.8) that are a
# `security` item, each with its title's word: every change a write with the step-up makes,
# as each can change which credential an agent acts with. `token_rejected` is none.
WRITE_CREDENTIAL_TITLES = {
    "credential_created": "forge_credential_created",
    "token_replaced": "forge_credential_replaced",
    "repositories_changed": "forge_credential_repositories",
    "credential_deleted": "forge_credential_deleted",
    # An assignment's words; a default's (`default` in the record) are `DEFAULT_TITLES`.
    "assigned": "forge_credential_assigned",
    "unassigned": "forge_credential_unassigned",
}
DEFAULT_TITLES = {
    "assigned": "forge_credential_default_set",
    "unassigned": "forge_credential_default_removed",
}
FORGE_SECURITY = (*FORGE_ADDED, "not_admin", *WRITE_CREDENTIAL_TITLES)
# The changes of `decision_model_changed` (§11.9) that carry `from` and `to`: a `PATCH`'s.
DECISION_MODEL_CHANGES_WITH_VALUES = ("threshold", "daily_limit")
# The changes of `decision_model_changed` that are a `security` item, with their title's word:
# what decides what reaches the owner's agents unread. A `threshold` only when it went down and
# a `daily_limit` only when it went up (`decision_model_alarm`); `rejected` never.
DECISION_MODEL_TITLES = {
    "set": "decision_model_set",
    "replaced": "decision_model_replaced",
    "removed": "decision_model_removed",
    "threshold": "decision_model_threshold_lowered",
    "daily_limit": "decision_model_daily_limit_raised",
}


def decision_model_alarm(data: dict[str, Any]) -> str | None:
    """The title's word of a `decision_model_changed` record that is a `security` item, None
    for one that holds more for the owner, for `rejected`, and for what is no record of ours.
    Kept in step with `items.records_without_item`."""
    change = data.get("change")
    if change in ("set", "replaced", "removed"):
        return DECISION_MODEL_TITLES[change]
    before, after = data.get("from"), data.get("to")
    if not isinstance(before, (int, float)) or not isinstance(after, (int, float)):
        return None
    if isinstance(before, bool) or isinstance(after, bool):
        return None
    if change == "threshold" and after < before:
        return DECISION_MODEL_TITLES[change]
    if change == "daily_limit" and after > before:
        return DECISION_MODEL_TITLES[change]
    return None


# Records that are `inbox` items, open until their matter is closed (§18.1).
INBOX = ("registration_pending", "mail_disabled", "agents_not_listening")
# Records that are `inbox` items read by a read mark, as any notice (§18.1).
NOTICES = ("moderation_applied", "restricted_changed")
# A message of an agent with trust `outside` to its owner who is no member: their `chat` item
# (§9.1, §18.1), read by its read mark or by the owner's mark in that chat.
OUTSIDE_CHAT = "outside_chat"


def open_records(conn: Connection, rows: Sequence[Any]) -> set[int]:
    """The numbers of the inbox records among `rows` whose matter is still open (§18.1, §18.7):
    the one rule the bell (`items._record_items`) and the sweep (`retention`) read, in one
    statement per type per call, two for `mail_disabled` when a human in `rows` has a disabled
    address (the settings, then the newest record), whoever's records `rows` holds. A paged
    listing calls it once per chunk, so this bounds the statements per call, not per request:

    - `registration_pending`: while the registration it names waits for a decision;
    - `mail_disabled`: the human's newest record of the type, while the address stays
      disabled: one item per human, however often it was disabled;
    - `agents_not_listening`: the human's newest record of the type, while its count is not 0.
      The bell lists it only while an instance is away under the `bell` mode, read live.
    """
    by_type: dict[str, list[Any]] = {}
    for row in rows:
        if row.type in INBOX:
            by_type.setdefault(row.type, []).append(row)
    kept: set[int] = set()
    pending = by_type.get("registration_pending", [])
    if pending:
        waiting = set(
            conn.execute(
                select(t.account_registration.c.human_id).where(
                    t.account_registration.c.human_id.in_(
                        {str((row.data or {}).get("human")) for row in pending}
                    ),
                    t.account_registration.c.status == "pending",
                )
            ).scalars()
        )
        kept |= {row.n for row in pending if str((row.data or {}).get("human")) in waiting}
    disabled_rows = by_type.get("mail_disabled", [])
    if disabled_rows:
        disabled = set(
            conn.execute(
                select(t.notification_settings.c.human_id).where(
                    t.notification_settings.c.human_id.in_({row.human_id for row in disabled_rows}),
                    t.notification_settings.c.address_status == "disabled",
                )
            ).scalars()
        )
        newest = _newest(conn, "mail_disabled", {row.human_id for row in disabled_rows} & disabled)
        kept |= {row.n for row in disabled_rows if newest.get(row.human_id) == row.n}
    away = by_type.get("agents_not_listening", [])
    if away:
        newest = _newest(conn, "agents_not_listening", {row.human_id for row in away})
        kept |= {
            row.n
            for row in away
            if newest.get(row.human_id) == row.n and int((row.data or {}).get("instances", 0)) > 0
        }
    return kept


def _newest(conn: Connection, kind: str, human_ids: set[str]) -> dict[str, int]:
    """human id → the number of the human's newest record of `kind`."""
    if not human_ids:
        return {}
    c = t.account_record.c
    return {
        human_id: int(n)
        for human_id, n in conn.execute(
            select(c.human_id, func.max(c.n))
            .where(c.human_id.in_(human_ids), c.type == kind)
            .group_by(c.human_id)
        ).all()
    }


def lock_human(conn: Connection, human_id: str) -> None:
    """The human's row, locked for the rest of the caller's transaction: the records are
    appended under it."""
    principal_locks.lock_human(conn, human_id)


def lock_humans(conn: Connection, human_ids: Iterable[str]) -> None:
    """Every one of the humans' rows, one by one in ascending order of their ids: a change
    that locks several humans takes them all up front, so that two changes over overlapping
    people lock them in one order (hub/context/notifications.md, f37012c4)."""
    for human_id in sorted(set(human_ids)):
        lock_human(conn, human_id)


def write(conn: Connection, human_id: str, kind: str, data: dict[str, Any]) -> int:
    """Append one record for `human_id` inside the caller's transaction; returns `n`."""
    lock_human(conn, human_id)
    previous = conn.execute(
        select(func.max(t.account_record.c.at)).where(t.account_record.c.human_id == human_id)
    ).scalar()
    now = clock.now()
    at = max(now, previous) if previous is not None else now
    result = conn.execute(
        insert(t.account_record).values(human_id=human_id, type=kind, data=data, at=at)
    )
    key = result.inserted_primary_key
    if key is None:
        raise RuntimeError("the record insert returned no number")
    wakeups.ring(conn, "bell", human_id)  # a held bell of the human looks again
    return int(key[0])


def personal_request(conn: Connection, request: Any) -> None:
    """One record per state change of a personal request, for the human it is addressed
    to: ids and status, nothing of its content (§18.1)."""
    if not request.personal or request.to_human is None:
        return
    kind = {
        "open": "personal_request_created",
        "answered": "personal_request_answered",
        "withdrawn": "personal_request_withdrawn",
    }[request.status]
    write(
        conn,
        request.to_human,
        kind,
        {
            "request_id": request.id,
            "project_id": request.project_id,
            "org_id": request.org_id,  # an organisation's invitation has no project (§6.26)
            "status": request.status,
        },
    )


def forge_access_changed(
    conn: Connection, human_id: str, source: str, change: str, login: str | None
) -> None:
    """A change of the human's forge access (§11.4): `source` is `app` or `owner_token`.
    The account login names what was added; never a token."""
    write(
        conn,
        human_id,
        "forge_access_changed",
        {"forge": "github", "source": source, "change": change, "login": login},
    )


def decision_model_changed(
    conn: Connection,
    human_id: str,
    change: str,
    provider: str,
    model: str,
    *,
    before: Any = None,
    after: Any = None,
) -> None:
    """A change of the human's decision model (§11.9): `set`, `replaced`, `removed`, and from a
    `PATCH` `threshold` or `daily_limit` with the values in effect before and after (`from`,
    `to`). The provider and the model's name or `id` only: never the key or the endpoint."""
    data: dict[str, Any] = {"change": change, "provider": provider, "model": model}
    if change in DECISION_MODEL_CHANGES_WITH_VALUES:
        data |= {"from": before, "to": after}
    write(conn, human_id, "decision_model_changed", data)


def session_created(conn: Connection, human_id: str, data: dict[str, Any]) -> int:
    return write(conn, human_id, SIGN_IN, data)


def session_ended(conn: Connection, human_id: str, session_id: str, by: str) -> None:
    write(conn, human_id, "session_ended", {"session_id": session_id, "ended_by": by})


def sign_in_records(conn: Connection, human_id: str) -> dict[str, Any]:
    """The live `session_created` records of a human, by the session's public id."""
    since = clock.now() - KEPT
    rows = conn.execute(
        select(t.account_record).where(
            t.account_record.c.human_id == human_id,
            t.account_record.c.type == SIGN_IN,
            t.account_record.c.at >= since,
        )
    ).all()
    return {row.data.get("session_id"): row for row in rows}


def sessions_rev(conn: Connection, human_id: str) -> str | None:
    """`sessions_rev` of `GET /me/notifications` (§18.2): from the number of the human's
    newest live session record, never its `at`, which two records may share; None when
    there is none. The number is the one `GET /auth/sessions` names as `created.record`."""
    newest = conn.execute(
        select(func.max(t.account_record.c.n)).where(
            t.account_record.c.human_id == human_id,
            t.account_record.c.type.in_(SESSION_RECORDS),
            t.account_record.c.at >= clock.now() - KEPT,
        )
    ).scalar()
    return None if newest is None else f"acr-{newest}"
