"""Invitations for humans (docs/api.md §3.4): what an invitation is, when it admits, and
who hears of it.

An invitation is for one person, one project, one trust and one role; it is used once and it
expires. Whether it still admits — open, its project not closed, no role `proxy` (an
agent's alone, §2.3), its issuer still holding the authority it needs — is one predicate,
used by the page, by accepting and by registration (§2.7.1), so the three never disagree.

An invitation by handle is bound to one account at issue and has no link: the hub files a
personal `consent` request to that person (§7), the `invitation` proposal kind, and their `go`
accepts it in the transaction of the answer, their `no` declines it. Whoever ends such an
invitation on purpose (a revocation, a void, its expiry, the person's account deleted or their
joining another way) ends the row first and then withdraws the request; `settle` itself ends
only a row that is still open, which is the case of the person's own `no` and withdrawal, and of
a `go` that no longer applies.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, Connection, Engine, and_, insert, select, update

from maity_hub import clock, proposals, worker_runs
from maity_hub import tables as t
from maity_hub.auth import sessions
from maity_hub.errors import ApiError, invalid, not_found, rate_limited, require_open
from maity_hub.events import Actor, emit, lock_project, newest_seq
from maity_hub.plain_text import plain_line
from maity_hub.policy import CLOSED_STATES
from maity_hub.principals import handles_of
from maity_hub.ratelimit import Limiter
from maity_hub.scopes import PROXY_IS_FOR_AGENTS, has_scope, joined_expert_fields

log = logging.getLogger(__name__)

TTL_DEFAULT, TTL_MIN, TTL_MAX = 86_400, 60, 604_800
NOTE_MAX = 1024  # bytes of UTF-8
LISTED_FOR = timedelta(days=30)  # a used, revoked, voided or expired one stays listed
PER_PROJECT = Limiter(
    20, 3600, name="invitations.PER_PROJECT"
)  # issued per project per hour (§3.4)
KINDS = (
    "invitation_created",
    "invitation_revoked",
    "invitation_voided",
    "invitation_used",
    "invitation_declined",
)
KIND = "invitation"  # the proposal kind of an invitation by handle's request (§3.4, §7)
# Invitations open to one person at once, across the instance: a project's by handle (§3.4)
# and an organisation's that reached them as a request (§6.26), one count for both.
OPEN_INVITATIONS_PER_INVITEE = 10
# The longest `Retry-After` over that count: the first expiry can be days away, and a
# decline or revocation may free a place sooner, so a client asks again a day later at most.
INVITEE_WAIT_MAX = 86_400
INTERVAL = 60.0  # the sweep of expired invitations by handle
# Only the owner invites to these: the roles that themselves invite (§3.4).
# What only a caller with trust `owner` grants (§2.3 "The owner's rights").
OWNER_TRUSTS = ("owner", "admin")


def state(row: Any, now: datetime | None = None) -> str:
    """`used`, `revoked`, `voided`, `declined`, `expired` or `open`."""
    if row.used_at is not None:
        return "used"
    if row.revoked_at is not None:
        return "revoked"
    if row.voided_at is not None:
        return "voided"
    if row.declined_at is not None:
        return "declined"
    if row.expires_at <= (now or clock.now()):
        return "expired"
    return "open"


def _not_ended() -> ColumnElement[bool]:
    """`state` in SQL, all but the expiry: not used, revoked, voided or declined. Open once
    `expires_at` is also later than the moment the caller compares it with."""
    c = t.invitation.c
    return and_(
        c.used_at.is_(None),
        c.revoked_at.is_(None),
        c.voided_at.is_(None),
        c.declined_at.is_(None),
    )


def view(
    row: Any, project_slug: str, url: str | None = None, handle: str | None = None
) -> dict[str, Any]:
    """The invitation as its issuers see it; `url`, with the token, only when issued, and
    never for an invitation by handle. `handle` is the bound account's handle as it is now
    (`handles_now`); without it, the handle at issue."""
    found = {
        "id": row.id,
        "project": project_slug,
        "trust": row.trust,
        "role": row.role,
        "address": row.address,
        "handle": handle if handle is not None else row.handle,
        "note": row.note,
        "created_by": row.created_by,
        "created_at": clock.rfc3339(row.created_at),
        "expires_at": clock.rfc3339(row.expires_at),
        "used_at": clock.rfc3339_or_none(row.used_at),
        "used_by": row.used_by,
        "revoked_at": clock.rfc3339_or_none(row.revoked_at),
        "voided_at": clock.rfc3339_or_none(row.voided_at),
        "declined_at": clock.rfc3339_or_none(row.declined_at),
        "via": row.via,
    }
    if url is not None:
        found["url"] = url
    return found


def handles_now(conn: Connection, rows: Sequence[Any]) -> dict[str, str]:
    """Per invitation by handle, the bound account's current handle: a rename shows."""
    current = handles_of(conn, (row.invitee_id for row in rows))
    return {row.id: current[row.invitee_id] for row in rows if row.invitee_id in current}


def may_issue(trust: str, role: str, issuer_trust: str, issuer_base: str) -> bool:
    """Trust `owner` or `admin`, and the role `proxy`, need the issuer to hold trust
    `owner`; the others `members:admin`. `issuer_base` is the issuer's `role_base`."""
    if trust in OWNER_TRUSTS or role == "proxy":
        return issuer_trust == "owner"
    return has_scope(issuer_trust, issuer_base, "human", "members:admin")


def issuer_holds(conn: Connection, row: Any) -> bool:
    """Whether the issuer is still an active human member with the authority it needs, and
    an account not suspended (§16.8)."""
    issuer = conn.execute(
        select(t.membership.c.trust, t.membership.c.role_base)
        .join(t.human, t.human.c.id == t.membership.c.human_id)
        .where(
            t.membership.c.project_id == row.project_id,
            t.membership.c.human_id == row.created_by,
            t.membership.c.active.is_(True),
            t.human.c.suspended_at.is_(None),
        )
    ).first()
    return issuer is not None and may_issue(row.trust, row.role, issuer.trust, issuer.role_base)


def proxy_refusal(row: Any) -> ApiError | None:
    """An invitation that names the role `proxy`, issued before a proxy was an agent only
    (§2.3, the maintainer's decision of 2026-12-22), admits nobody: its accept is `forbidden`
    with `proxy_is_for_agents`. None for any other."""
    if row.role != "proxy":
        return None
    return ApiError(
        403,
        "forbidden",
        "the role proxy is for agents only: ask the inviter for an invitation with another role",
        {"reason": PROXY_IS_FOR_AGENTS},
    )


def admits(conn: Connection, row: Any, project: Any, now: datetime | None = None) -> bool:
    """§3.4's predicate: open, its project not closed, its issuer with authority, and no
    role `proxy` (`proxy_refusal`)."""
    return (
        state(row, now) == "open"
        and project.state not in CLOSED_STATES
        and row.role != "proxy"
        and issuer_holds(conn, row)
    )


def admits_address(conn: Connection, normalized: str, *, lock: bool = False) -> bool:
    """Whether an open, address-bound invitation admits this address to register under
    `closed` or `allowlist` (§2.7.1, §3.4). An invitation without an address admits
    nobody to register.

    With `lock` (completion), the projects of the candidates are locked first, in id
    order, and the invitations read again `FOR UPDATE` under them: a revocation, an
    accept, a project's closing and an issuer's demotion all take the project's lock, so
    each either commits before this read or waits until the account exists. The lock
    order — address, then projects, then invitation rows — is the one every other path
    keeps (none takes an address lock after a project's)."""
    now = clock.now()
    query = select(t.invitation).where(
        t.invitation.c.address_normalized == normalized,
        _not_ended(),
        t.invitation.c.expires_at > now,
    )
    if lock:
        locked = sorted({row.project_id for row in conn.execute(query)})
        for project_id in locked:
            lock_project(conn, project_id)
        # Only the projects locked above decide: an invitation of another project that
        # appears in between was never locked, and admits nothing in this completion.
        query = query.where(t.invitation.c.project_id.in_(locked)).with_for_update()
    rows = conn.execute(query).all()
    for row in rows:
        state = conn.execute(
            select(t.project.c.state).where(t.project.c.id == row.project_id)
        ).scalar()
        if state not in CLOSED_STATES and row.role != "proxy" and issuer_holds(conn, row):
            return True
    return False


def account_address(conn: Connection, human_id: str) -> str | None:
    """The account's verified address (§18.4), normalized, or None. An address that is
    only pending, or none at all, is None: with it an address-bound invitation is
    `invitation_address_mismatch`. A `disabled` address was verified and stays the
    account's."""
    return conn.execute(
        select(t.notification_settings.c.address_normalized).where(
            t.notification_settings.c.human_id == human_id,
            t.notification_settings.c.address_status.in_(("verified", "disabled")),
        )
    ).scalar()


def audience(conn: Connection, project_id: str, *also: str) -> list[str]:
    """`member:<id>` of every human `members:admin` holder (§3.4), and `also`."""
    from maity_hub import access

    found = access.admin_humans(conn, project_id)
    return found + [token for token in also if token not in found]


def announce(conn: Connection, kind: str, row: Any, actor: Actor, *also: str) -> None:
    """An invitation event: its id, role and whether it is address-bound, never the
    address and never the token (§3.4)."""
    emit(
        conn,
        row.project_id,
        kind,
        audience(conn, row.project_id, *also),
        {
            "id": row.id,
            "trust": row.trust,
            "role": row.role,
            "address_bound": row.address is not None,
            "handle_bound": row.invitee_id is not None,
        },
        actor=actor,
        subject=("invitation", row.id),
    )


def void(conn: Connection, row: Any, actor: Actor | None, reason: str = "issuer") -> None:
    """The issuer lost the authority the invitation needs (`issuer`), or the invited person's
    account is gone (`invitee`): void it, tell the issuer, and withdraw the request of an
    invitation by handle."""
    conn.execute(
        update(t.invitation)
        .where(t.invitation.c.id == row.id)
        .values(voided_at=clock.now(), void_reason=reason)
    )
    after = conn.execute(select(t.invitation).where(t.invitation.c.id == row.id)).one()
    announce(conn, "invitation_voided", after, actor or Actor(None), f"member:{row.created_by}")
    end_request(conn, after, f"invitation_voided:{reason}")


def revoke(conn: Connection, row: Any, actor: Actor) -> None:
    """An open invitation revoked by a `members:admin` holder, under the project's lock."""
    conn.execute(
        update(t.invitation).where(t.invitation.c.id == row.id).values(revoked_at=clock.now())
    )
    after = conn.execute(select(t.invitation).where(t.invitation.c.id == row.id)).one()
    announce(conn, "invitation_revoked", after, actor)
    end_request(conn, after, "invitation_revoked")


def use(conn: Connection, row: Any, human_id: str, actor: Actor) -> None:
    used = conn.execute(
        update(t.invitation)
        .where(t.invitation.c.id == row.id, t.invitation.c.used_at.is_(None))
        .values(used_at=clock.now(), used_by=human_id)
    ).rowcount
    if used != 1:  # under the project's lock this cannot happen; never two uses
        raise not_found()
    after = conn.execute(select(t.invitation).where(t.invitation.c.id == row.id)).one()
    announce(conn, "invitation_used", after, actor)
    end_request(conn, after, "invitation_used")


def end_request(conn: Connection, row: Any, reason: str) -> None:
    """Withdraw the open request of an invitation by handle whose row was just ended. Its
    settlement finds the row ended and changes nothing."""
    if row.request_id is None:
        return
    from maity_hub.routes.requests import close_request

    close_request(conn, row.request_id, "withdrawn", None, reason=reason)


# --- the membership ------------------------------------------------------------------------


def admit(
    conn: Connection,
    row: Any,
    human_id: str,
    via: str | None,
    actor_of: Callable[[int], Actor],
) -> dict[str, Any]:
    """Make the person a member with the invitation's trust and role and mark it used, in
    the caller's transaction under the project's lock, once every check of accept passed
    (§3.4). Their other open invitations by handle to this project end with it. Returns the
    new member's view."""
    from maity_hub import project_roles, restricted, start_tabs
    from maity_hub.member_views import member_view

    now = clock.now()
    project = conn.execute(select(t.project).where(t.project.c.id == row.project_id)).one()
    in_set_before = restricted.resolve(conn, project)  # who enters is told to the set (§6.4)
    result = conn.execute(
        insert(t.membership).values(
            project_id=row.project_id,
            human_id=human_id,
            trust=row.trust,
            role=row.role,
            # A role still named by an open invitation cannot be removed (§2.3).
            role_base=project_roles.base_of(project, row.role),
            **joined_expert_fields(row.role),  # a steward's sources (§2.3 "The steward")
            areas=[],
            capabilities=[],
            joined_at=now,
            joined_seq=newest_seq(conn, row.project_id),
            last_seen_at=now,
            changed_via=via,
        )
    )
    key = result.inserted_primary_key
    assert key is not None
    membership_id = int(key[0])
    # It opens as the last tab and is no star any more (§5.1): one lock of the human's row.
    start_tabs.membership_made(conn, human_id, row.project_id)
    actor = actor_of(membership_id)
    use(conn, row, human_id, actor)
    joined(conn, row.project_id, human_id, actor, keep=row.id)
    new = conn.execute(select(t.membership).where(t.membership.c.id == membership_id)).one()
    found = member_view(conn, new)
    emit(
        conn,
        row.project_id,
        "member_joined",
        ["all"],
        found,
        actor=actor,
        subject=("member", human_id),
    )
    restricted.entered(
        conn, row.project_id, in_set_before, "joined", restricted.person(conn, membership_id), actor
    )
    # An invitation with trust admin or owner is told to the project's other owners, never to
    # the inviter or the person who accepted it (§18.1).
    from maity_hub.notifications import security_events

    security_events.trust_raised(conn, row.project_id, new, None, [row.created_by])
    return found


def joined(
    conn: Connection, project_id: str, human_id: str, actor: Actor, keep: str | None = None
) -> None:
    """The person became a member of the project: their open invitations by handle to it
    are used up, as an address-bound one is on `already_member` (§3.4), and their requests
    withdrawn. `keep` is the invitation that made them a member."""
    for other in _open_by_handle(conn, project_id, human_id):
        if other.id != keep:
            use(conn, other, human_id, actor)


def _open_by_handle(conn: Connection, project_id: str, human_id: str) -> list[Any]:
    c = t.invitation.c
    rows = conn.execute(
        select(t.invitation)
        .where(c.project_id == project_id, c.invitee_id == human_id, _not_ended())
        .order_by(c.created_at, c.id)
    ).all()
    return [row for row in rows if state(row) == "open"]


# --- issuing by handle ---------------------------------------------------------------------


def bound(conn: Connection, handle: str) -> str:
    """The id of the person an invitation by `handle` binds: the approved, active human whose
    handle or live alias it is (§6.24); else `invalid` with `details.fields.handle` (§3.4):
    `format`, `unknown` (nobody, a deleted, pending or suspended account, a deleted
    organisation, or an agent's handle, which is unique only within its owner's profiles and
    names nobody here) or `not_a_person` (a live organisation's handle). As `PUT
    /people/{handle}/contact` answers (§6.29): handles are public, so telling an active person
    from every other name is no secret, and nothing tells a deleted, pending or suspended
    account from a name that is nobody's."""
    from maity_hub import handles

    if not handles.FORMAT.fullmatch(handle):
        raise invalid({"handle": "format"}, "not a valid handle")
    human_id = handles.human_id_of(conn, handle)
    if human_id is None:
        org_id = handles.org_id_of(conn, handle)
        org = (
            None
            if org_id is None
            else conn.execute(select(t.org.c.deleted_at).where(t.org.c.id == org_id)).first()
        )
        if org is not None and org.deleted_at is None:
            raise invalid({"handle": "not_a_person"}, "this handle is not a person's")
        raise invalid({"handle": "unknown"}, "no person has this handle")
    found = conn.execute(select(t.human).where(t.human.c.id == human_id)).one()
    if (
        found.deleted_at is not None
        or found.account_status != "active"
        or found.suspended_at is not None
        or _unconfirmed(conn, found.id)  # answers as nobody (§2.11.4)
    ):
        raise invalid({"handle": "unknown"}, "no person has this handle")
    return str(human_id)


def _unconfirmed(conn: Connection, human_id: str) -> bool:
    from maity_hub import unconfirmed

    return unconfirmed.is_unconfirmed(conn, human_id)


def invitee(conn: Connection, human_id: str, project_id: str) -> Any:
    """The person `bound` found, read again under the person's `account_lock` (shared,
    taken before the project's lock, in the order `write_guard` gives every human
    transaction) and the project's lock: still an approved, active account (else `unknown`,
    as above), not a member of the project (`member`) and not named by an open invitation of
    it (`invited`). The account lock makes the issue and a deletion of the account go in
    turn: the deletion either waits for this transaction and its cleanup then voids the new
    invitation (`invitee_deleted`), or has committed, and the row read here says deleted."""
    found = conn.execute(select(t.human).where(t.human.c.id == human_id)).one()
    if (
        found.deleted_at is not None
        or found.account_status != "active"
        or found.suspended_at is not None
        or _unconfirmed(conn, found.id)
    ):
        raise invalid({"handle": "unknown"}, "no person has this handle")
    member = conn.execute(
        select(t.membership.c.id).where(
            t.membership.c.project_id == project_id,
            t.membership.c.human_id == human_id,
            t.membership.c.active.is_(True),
        )
    ).first()
    if member is not None:
        raise invalid({"handle": "member"}, "this person is a member already")
    if _open_by_handle(conn, project_id, human_id):
        raise invalid({"handle": "invited"}, "an open invitation names this person already")
    return found


def invitee_wait(conn: Connection, human_id: str) -> int | None:
    """None while the person may get one more invitation, else the seconds until the first
    of their open ones expires, at most `INVITEE_WAIT_MAX`. At most
    `OPEN_INVITATIONS_PER_INVITEE` open at once, one count for a project's invitations by
    handle (§3.4) and an organisation's invitations whose request went to the person
    (§6.26). Open is read from the rows as they are now: one accepted, declined, revoked,
    voided, superseded or past its `expires_at` no longer counts, whether or not the sweep
    has ended it yet. Counted under the person's row lock, so two projects or organisations
    at once count both; the paths that close an invitation do not take that lock, so a count
    taken just before one commits can only refuse once too often, never let an eleventh in."""
    from maity_hub.notifications import records

    records.lock_human(conn, human_id)
    now = clock.now()
    c = t.invitation.c
    # No bound on `created_at`: a maintenance window moves an open invitation's `expires_at`
    # (`maintenance.shift`), so an open one can be older than its lifetime and still count.
    # An exempt one, issued to a person who follows its inviter, takes no place (§3.4).
    by_projects = conn.execute(
        select(c.expires_at).where(
            c.invitee_id == human_id, _not_ended(), c.expires_at > now, c.exempt.is_(False)
        )
    ).scalars()
    o = t.org_invitation.c
    # The row decides: an expired row stays `live`, and its request open, until the sweep,
    # and is not counted from its `expires_at` on. A live row's request is always open (every
    # close of the request settles the row in its transaction), so the request's status
    # narrows the person's requests without leaving out one that counts.
    by_orgs = conn.execute(
        select(o.expires_at)
        .join(t.request, t.request.c.id == o.request_id)
        .where(
            t.request.c.to_human == human_id,
            t.request.c.status == "open",
            o.live.is_(True),
            o.expires_at > now,
            o.exempt.is_(False),
        )
    ).scalars()
    expiries = [*by_projects, *by_orgs]
    if len(expiries) < OPEN_INVITATIONS_PER_INVITEE:
        return None
    wait: timedelta = min(expiries) - now
    return min(INVITEE_WAIT_MAX, max(1, math.ceil(wait.total_seconds())))


def check_invitee_rate(conn: Connection, human_id: str) -> None:
    """`invitee_wait` for a project's invitation by handle: over the count, 429 with
    `Retry-After` (§3.4)."""
    wait = invitee_wait(conn, human_id)
    if wait is not None:
        raise rate_limited(wait)


def follows(conn: Connection, human_id: str, inviter_id: str) -> bool:
    """Whether `human_id` has the inviter as a contact, that is, follows them (§6.29), at this
    moment: their invitation is then exempt from the per-person limits (§3.4, §6.26)."""
    from maity_hub import contacts

    return contacts.has(conn, human_id, inviter_id)


def invited_once(conn: Connection, inviter_id: str, invitee_id: str) -> bool:
    c = t.invitation_once.c
    found = conn.execute(
        select(c.at).where(c.inviter_id == inviter_id, c.invitee_id == invitee_id)
    ).first()
    return found is not None


def person_limits(conn: Connection, inviter_id: str, invitee_id: str) -> bool:
    """§3.4, "Contacts, once and the pause", for a project's invitation by handle, after the
    handle's own checks (`invitee`): whether it is exempt. A person who follows the inviter is
    invited past every rule here; otherwise "once" refuses a second invitation by handle from
    the same inviter, whatever became of the first and whichever project it was for, and then
    the ten open invitations to one person apply (`check_invitee_rate`). Taken under the
    person's row lock, so two issues from one inviter to one person go in turn and the second
    reads the first's record."""
    from maity_hub.notifications import records

    records.lock_human(conn, invitee_id)
    if follows(conn, invitee_id, inviter_id):
        return True
    if invited_once(conn, inviter_id, invitee_id):
        raise ApiError(
            403,
            "forbidden",
            "you have invited this person once already; they can follow you to receive more "
            "invitations",
            {"reason": "already_invited"},
        )
    check_invitee_rate(conn, invitee_id)
    return False


def remember_once(conn: Connection, inviter_id: str, invitee_id: str, at: datetime) -> None:
    """Record that the inviter invited the person by handle, an exempt invitation too; a pair
    recorded already keeps its first time. Called under the person's row lock that
    `person_limits` took, so no second writer of the pair runs between the read and the
    insert."""
    if not invited_once(conn, inviter_id, invitee_id):
        conn.execute(
            insert(t.invitation_once).values(inviter_id=inviter_id, invitee_id=invitee_id, at=at)
        )


def file_request(
    conn: Connection,
    mine: Any,
    caller: Any,
    invitation_id: str,
    person: Any,
    project_name: str,
    trust: str,
    role: str,
    note: str | None,
) -> str:
    """The personal consent request to the invited person (§3.4, §7), in the inviter's
    name; returns its id."""
    from maity_hub.routes.requests import file_to_human

    found = conn.execute(
        select(t.human.c.display_name, t.human.c.handle).where(t.human.c.id == caller.human_id)
    ).one()
    # By name and handle, as the invitation page shows the inviter (§3.4): a name alone can
    # be anyone's. On one line, whatever was stored before the rule (§1.7.1).
    inviter = f"{plain_line(found.display_name or '')} (@{found.handle})".lstrip()
    summary = (
        f"{inviter} invites you to the project {project_name} as {role} with trust {trust}. "
        "You become a member only if you say go."
    )
    if note:
        summary += f"\n\n{note}"
    return file_to_human(
        conn,
        mine,
        caller,
        person.id,
        f"Join {project_name} as {role} ({trust})"[: t.TITLE],
        summary,
        {
            "kind": KIND,
            "invitation_id": invitation_id,
            "project_id": mine.project.id,
            "to": person.id,
        },
    )


# --- the answer ----------------------------------------------------------------------------


def _stale(request_id: str, error: ApiError, reason: str) -> proposals.Stale:
    return proposals.Stale(error, request_id, reason)


def standing_refusal(conn: Connection, caller: Any) -> ApiError | None:
    """§3.4, §2.6.5: an invitation is accepted only from a session in good standing, by its
    token and by a `go` on the request of one by handle alike, and so is an organisation's
    (§6.26, `org_invitations.settle`); the refusal, or None. A caller
    without a session (none answers here today) is refused as well."""
    if sessions.caller_in_good_standing(conn, caller):
        return None
    return sessions.not_in_good_standing(
        "confirm this session's sign-in, or sign in with your password, to accept"
    )


def settle(conn: Connection, s: proposals.Settlement) -> None:
    """`go` accepts with the checks of §3.4's accept; `no`, and the person's own withdrawal,
    decline. A `go` that no longer applies withdraws the request (`proposals.Stale`), and the
    withdrawal settles the row as the facts say: used up for a member already, voided for an
    issuer without the authority, left alone when expired. The answering route holds the
    project's lock."""
    if s.outcome == "go":
        # First, as on the token's accept: a `go` from a session not in good standing
        # changes nothing, and the request stays open (the answer's transaction rolls back).
        refusal = standing_refusal(conn, s.answerer)
        if refusal is not None:
            raise refusal
    proposal = s.proposal
    row = conn.execute(
        select(t.invitation).where(t.invitation.c.id == proposal["invitation_id"])
    ).first()
    if row is None or state(row) != "open":
        if s.outcome == "go":
            error = ApiError(
                409,
                "invalid_transition",
                "the invitation is no longer open",
                {"reason": "invitation_stale"},
            )
            raise _stale(s.request.id, error, "invitation_stale")
        return
    human_id = proposal["to"]
    member = conn.execute(
        select(t.membership.c.id).where(
            t.membership.c.project_id == row.project_id,
            t.membership.c.human_id == human_id,
            t.membership.c.active.is_(True),
        )
    ).scalar()
    holds = issuer_holds(conn, row)
    if s.outcome != "go":
        if member is not None:
            use(conn, row, human_id, Actor(member))
        elif not holds:
            void(conn, row, None)
        else:
            conn.execute(
                update(t.invitation)
                .where(t.invitation.c.id == row.id)
                .values(declined_at=clock.now())
            )
            after = conn.execute(select(t.invitation).where(t.invitation.c.id == row.id)).one()
            announce(conn, "invitation_declined", after, Actor(None, human_id=human_id))
        return
    project = conn.execute(select(t.project).where(t.project.c.id == row.project_id)).one()
    require_open(project.state)  # the request stays open with the invitation
    if member is not None:
        raise _stale(
            s.request.id,
            invalid({"request": "already_member"}, "you are a member already"),
            "already_member",
        )
    refusal = proxy_refusal(row)
    if refusal is not None:  # the withdrawal declines it: no go can ever accept it
        raise _stale(s.request.id, refusal, PROXY_IS_FOR_AGENTS)
    if not holds:
        error = ApiError(
            403,
            "forbidden",
            "the inviter can no longer grant this invitation",
            {"reason": "invitation_void"},
        )
        raise _stale(s.request.id, error, "invitation_void")
    # In the answerer's name, as an accept by token writes it: their session, credential and
    # `via` on the membership and its events; the hub's own close has no answerer.
    caller = s.answerer
    if caller is not None:
        admit(conn, row, human_id, caller.via, caller.actor)
    else:
        via = s.closer.via if s.closer is not None else None
        admit(conn, row, human_id, via, lambda membership_id: Actor(membership_id, via=via))


proposals.register(
    KIND,
    settle,
    proposals.Answerer(
        refusal="the invited person answers an invitation", predicate=proposals.the_invitee
    ),
)


# --- expiry and the account's deletion -----------------------------------------------------


def expire(conn: Connection) -> None:
    """Withdraw the requests of the invitations by handle that expired, each under its
    project's lock, the projects in the order of their ids."""
    c = t.invitation.c
    due = c.request_id.is_not(None) & _not_ended() & (c.expires_at <= clock.now())
    open_request = (
        select(t.request.c.id)
        .where(t.request.c.id == c.request_id, t.request.c.status == "open")
        .exists()
    )
    projects = select(c.project_id).where(due, open_request).distinct().order_by(c.project_id)
    for project_id in list(conn.execute(projects).scalars()):
        lock_project(conn, project_id)
        for row in conn.execute(
            select(t.invitation).where(due, open_request, c.project_id == project_id)
        ).all():
            end_request(conn, row, "invitation_expired")


def invitee_deleted(conn: Connection, human_id: str) -> None:
    """The invited person's account is being deleted: their open invitations by handle are
    voided (`invitee`), and their requests withdrawn (§2.9)."""
    projects = (
        select(t.invitation.c.project_id)
        .where(t.invitation.c.invitee_id == human_id)
        .distinct()
        .order_by(t.invitation.c.project_id)
    )
    for project_id in list(conn.execute(projects).scalars()):
        lock_project(conn, project_id)
        for row in _open_by_handle(conn, project_id, human_id):
            void(conn, row, None, "invitee")


def sweep(engine: Engine) -> None:
    from maity_hub.events import transaction

    with transaction(engine) as conn:  # the withdrawal's events wake their readers
        expire(conn)


class Worker(worker_runs.SweepWorker):
    """Withdraws the requests of expired invitations by handle, every minute (§3.4)."""

    claim_name, thread_name, logger = "invitations", "maity-invitations", log
    failed = "the sweep of expired invitations by handle failed"
    skip_in_window = True

    def __init__(self, engine: Engine, interval: float | None = None) -> None:
        super().__init__(engine)
        self.interval = INTERVAL if interval is None else interval

    def step(self, held: worker_runs.Claim) -> None:
        sweep(self.engine)
