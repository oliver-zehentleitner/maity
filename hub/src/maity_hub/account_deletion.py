"""Deleting your own account (docs/api.md §2.9).

Two steps, so that neither a stolen session nor a read mailbox alone deletes an account:
`POST /me/deletion` with the proof of §2.8.1 and the step-up records a request and mails
a link to the verified address; the link's page asks once more, and its `POST` deletes
the account in one transaction.

The request is a row of `account_deletion` (`live` while it may be confirmed), the link a
signed token (`notifications.tokens`, purpose `account_deletion`) that carries a nonce
whose sha256 is the row's id: the link is bound to that one request and dead once it is
withdrawn, replaced, used or expired. `DELETE /me/deletion`, a newer request, a password
change and a change or removal of the verified address withdraw it (`withdraw`).

The deletion reuses what each removal already does — a membership's removal (§6.2), a
profile's deletion (§6.3), a runner's removal with `agents: stop` (§15.3), an
invitation's voiding (§3.4), a request's withdrawal (§7) — all on the one connection of
the page's `POST`, inside `events.transaction`, so a failure anywhere undoes all of it
and no event is announced. The account row stays with `deleted_at`; its handle stays
taken (the unique column), so it never comes to mean someone else.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta
from typing import Any

from sqlalchemy import Connection, delete, func, insert, select, update

from maity_hub import (
    avatars,
    chat_access,
    chat_access_history,
    clock,
    contacts,
    forge_identity,
    forge_project_tokens,
    invitations,
    namespace,
    orgs,
    placements,
    public_pages,
    runner_revoke,
    runners,
    wakeups,
    write_guard,
)
from maity_hub import tables as t
from maity_hub.admin import is_instance_admin
from maity_hub.auth import second_factor, sessions
from maity_hub.auth.caller import Caller
from maity_hub.config import Settings
from maity_hub.deleted_accounts import DELETED_NAME  # stored in the row, as a view shows one
from maity_hub.errors import ApiError, invalid, rate_limited
from maity_hub.events import Actor, lock_project
from maity_hub.mail import address as addresses
from maity_hub.mail import outbox
from maity_hub.mail import settings as mail_settings
from maity_hub.notifications import tokens
from maity_hub.notifications.address import verified_row
from maity_hub.ratelimit import Limiter

PURPOSE = "account_deletion"
VALID_FOR = timedelta(hours=24)
# Requests that mail the confirmation, per human (§2.8.6): each one is security mail, so a
# human cannot fill the security budget by asking again and again.
PER_HUMAN = Limiter(3, 3600, name="account_deletion.PER_HUMAN")
# Not a scrypt hash: `passwords.verify_password` answers False for it, whatever is given. Distinct
# from the load test's seed marker (`loadtest.NO_PASSWORD`), which `purge` deletes by.
NO_PASSWORD = "deleted"
ENDED_BY = "account_deleted"  # the sessions' `ended_by` (§2.6.5)
HUB = Actor(None)  # the events the deletion writes name no actor: the hub's own change


# --- the request (§2.9 step 1) ------------------------------------------------------------


def view(row: Any) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "requested_at": clock.rfc3339(row.requested_at),
        "expires_at": clock.rfc3339(row.expires_at),
    }


def pending(conn: Connection, human_id: str) -> Any:
    """The human's request that may still be confirmed, or None."""
    row = conn.execute(
        select(t.account_deletion).where(
            t.account_deletion.c.human_id == human_id, t.account_deletion.c.live.is_(True)
        )
    ).first()
    if row is None or clock.now() >= row.expires_at:
        return None
    return row


def withdraw(conn: Connection, human_id: str, by: str) -> bool:
    """Withdraw the human's pending request, if any (`by`: what withdrew it); its link
    is dead from now on. True when there was one, an expired one included."""
    done = conn.execute(
        update(t.account_deletion)
        .where(t.account_deletion.c.human_id == human_id, t.account_deletion.c.live.is_(True))
        .values(live=None, withdrawn_at=clock.now(), withdrawn_by=by)
    ).rowcount
    return bool(done)


def blocker(conn: Connection, human_id: str) -> ApiError | None:
    """Why the account cannot be deleted now: `namespace_owner` while a project in its
    namespace is not archived (§6.25), `last_instance_admin` for the instance's last
    admin (§16); None when nothing stands in the way."""
    open_projects = (
        conn.execute(
            select(t.project.c.id).where(
                t.project.c.owner_id == human_id, t.project.c.state != "archived"
            )
        )
        .scalars()
        .all()
    )
    try:
        namespace.namespace_owner_of(conn, human_id, open_projects)
    except ApiError as refusal:
        return refusal
    alone = orgs.owned_alone(conn, human_id)
    if alone:
        return ApiError(
            409,
            "org_last_owner",
            "the account is the last owner of an organisation",
            {"orgs": alone},
        )
    # The instance has one admin, the earliest account (`admin.instance_admin_id`): that
    # one is always the last.
    if is_instance_admin(conn, human_id):
        return ApiError(
            409,
            "last_instance_admin",
            "the instance's last admin cannot delete the account",
        )
    return None


def lock_account(conn: Connection, human_id: str) -> None:
    """Take the human's `account_lock` exclusively: the first lock of a deletion."""
    write_guard.lock_row(conn, human_id, shared=False)


def lock_first(conn: Connection, human_id: str) -> None:
    """The deletion's first pass, right after its account lock and before it writes anything:
    every organisation and then every project whose lock the deletion takes later, each set in
    the order of its ids (`_orgs_to_lock`, `_projects_to_lock`).

    After this pass the deletion takes no organisation's or project's lock it does not hold
    already. It writes the human's record (a withdrawn personal request, an ended session) and
    so locks the human's row long before its end, while the writers that file to the human or
    notify them (a personal request, a chat request, a restricted card's notice, an
    organisation's invitation, a jour fixe filing) hold their project's or organisation's lock
    and then lock the human's row. Both orders on one row deadlocked; now such a writer either
    holds its lock first, and the deletion waits for it here, holding no row of the human's, or
    waits for the deletion's commit. A lock taken later, out of these orders, could also wait
    for another deletion that holds it and waits for one of these. The human's account lock
    keeps the human's own calls from adding to the sets meanwhile (a runner attached, a
    membership made)."""
    for org_id in _orgs_to_lock(conn, human_id):
        orgs.lock(conn, org_id)
    for project_id in _projects_to_lock(conn, human_id):
        lock_project(conn, project_id)


def _orgs_to_lock(conn: Connection, human_id: str) -> list[str]:
    """The organisations the human belongs to (§6.26, "One organisation, one lock"), those
    with a live invitation to or from the human, and those a transfer the human started goes
    into, in the order of their ids."""
    found = set(
        _ids(conn, select(t.org_member.c.org_id).where(t.org_member.c.human_id == human_id))
    )
    invited = select(t.request.c.id).where(t.request.c.to_human == human_id)
    found.update(
        _ids(
            conn,
            select(t.org_invitation.c.org_id).where(
                t.org_invitation.c.live.is_(True),
                (t.org_invitation.c.invited_by == human_id)
                | t.org_invitation.c.request_id.in_(invited),
            ),
        )
    )
    from maity_hub import project_names

    found.update(
        str(row.proposal["to"])
        for row in project_names.started_by(conn, human_id)
        if row.proposal.get("to")
    )
    return sorted(found)


def _projects_to_lock(conn: Connection, human_id: str) -> list[str]:
    """Every project whose lock `delete_account` takes, in the order of their ids: the
    namespace's, those the removal of the human's runners locks (`runner_revoke.projects_to_lock`),
    those of the placements and invitations the human made, of the decisions their memberships
    hold, of their agents' memberships, of the transfers they started, of their own memberships,
    of the repositories they confirmed, of the forge project tokens they set
    (`forge_project_tokens.set_by_human`), of the invitations by handle to them and of the personal
    requests to them. Each part matches the query of the step that locks it."""
    found = set(_ids(conn, select(t.project.c.id).where(t.project.c.owner_id == human_id)))
    for runner_id in _ids(
        conn,
        select(t.runner.c.id).where(
            t.runner.c.owner_id == human_id, t.runner.c.removed_at.is_(None)
        ),
    ):
        found.update(runner_revoke.projects_to_lock(conn, runner_id))
    found.update(
        p.project_id
        for p in placements.active_rows(
            conn, t.placement.c.created_by == human_id, t.placement.c.membership_id.is_(None)
        )
    )
    now = clock.now()
    found.update(
        row.project_id
        for row in conn.execute(select(t.invitation).where(t.invitation.c.created_by == human_id))
        if invitations.state(row, now) == "open"
    )
    found.update(
        _ids(
            conn,
            select(t.request.c.project_id).where(
                t.request.c.id.in_(_held(human_id)), t.request.c.project_id.is_not(None)
            ),
        )
    )
    agents = select(t.agent_profile.c.id).where(t.agent_profile.c.owner_id == human_id)
    found.update(
        _ids(
            conn,
            select(t.membership.c.project_id).where(
                t.membership.c.agent_id.in_(agents), t.membership.c.active.is_(True)
            ),
        )
    )
    from maity_hub import project_names

    found.update(row.project_id for row in project_names.started_by(conn, human_id))
    found.update(
        _ids(
            conn,
            select(t.membership.c.project_id).where(
                t.membership.c.human_id == human_id, t.membership.c.active.is_(True)
            ),
        )
    )
    found.update(
        _ids(conn, select(t.project.c.id).where(t.project.c.repository_confirmed_by == human_id))
    )
    found.update(forge_project_tokens.set_by_human(conn, human_id))
    found.update(
        _ids(
            conn,
            select(t.invitation.c.project_id).where(t.invitation.c.invitee_id == human_id),
        )
    )
    found.update(
        _ids(
            conn,
            select(t.request.c.project_id).where(
                t.request.c.personal.is_(True),
                t.request.c.to_human == human_id,
                t.request.c.status == "open",
                t.request.c.project_id.is_not(None),
            ),
        )
    )
    return sorted(found)


def _verified_address(conn: Connection, human_id: str) -> str | None:
    # A disabled address receives nothing (§18.7): no way to confirm.
    row = verified_row(conn, human_id)
    return None if row is None else str(row.address)


def request(conn: Connection, hub: Settings, caller: Caller, confirm: str) -> dict[str, Any]:
    """`POST /me/deletion`: the proof (§2.8.1), the step-up (§2.8.4), the caller's own
    handle as `confirm`, then the refusals; records the request, replacing an older one,
    and mails the confirmation link. Returns the `deletion` view."""
    second_factor.require_proof(conn, caller)
    second_factor.require_step_up(conn, hub, caller)
    # The human's row orders this with a concurrent request, password change or deletion.
    human = conn.execute(
        select(t.human).where(t.human.c.id == caller.principal_id).with_for_update()
    ).one()
    if confirm != human.handle:
        raise invalid({"confirm": "mismatch"}, "confirm with your own handle")
    refusal = blocker(conn, human.id)
    if refusal is not None:
        raise refusal
    if not mail_settings.resolve(conn, hub.mail, hub.secret_key).complete:
        raise ApiError(409, "mail_not_configured", "the instance cannot send mail")
    address = _verified_address(conn, human.id)
    if address is None:
        raise ApiError(409, "address_unverified", "the account has no verified address")
    # Counted only once everything else let the request through: only a request that mails
    # spends one.
    wait = PER_HUMAN.hit(human.id)
    if wait:
        raise rate_limited(wait)
    withdraw(conn, human.id, "replaced")
    now = clock.now()
    nonce = secrets.token_urlsafe(24)
    conn.execute(
        insert(t.account_deletion).values(
            id=_digest(nonce),
            human_id=human.id,
            requested_at=now,
            expires_at=now + VALID_FOR,
            live=True,
        )
    )
    key = hub.mail.signing_key
    assert key is not None  # a complete mail setting includes the signing key
    token = tokens.make(
        key, {"h": human.id, "p": PURPOSE, "n": nonce, "x": int((now + VALID_FOR).timestamp())}
    )
    _mail(conn, hub.public_url, human, address, token)
    return {"requested_at": clock.rfc3339(now), "expires_at": clock.rfc3339(now + VALID_FOR)}


def _digest(nonce: str) -> str:
    return hashlib.sha256(nonce.encode()).hexdigest()


def export_url(public_url: str) -> str:
    """The dashboard's Security → Your data, which signs in and asks for the step-up before
    the export: never the API route (§2.9)."""
    return f"{public_url}/account/security/data"


def _mail(conn: Connection, public_url: str, human: Any, address: str, token: str) -> None:
    """The security mail of §2.9: what deletion does, the link to confirm and the link to
    the export. Sent whatever the security mode says, as the address's own confirmation
    is (§18.4); it counts against the security budget (§16.2)."""
    outbox.enqueue(
        conn,
        kind="security",
        human_id=human.id,
        to=address,
        extra_headers={"_purpose": PURPOSE},
        subject="[Maity] Confirm the deletion of your account",
        body=(
            f"Someone signed in to your Maity account at {public_url} and asked to delete "
            f"it on {clock.rfc3339(clock.now())}.\n\n"
            "Deleting it ends every session, removes your address, name, picture and "
            "settings, ends your memberships, deletes your agent profiles and removes your "
            "runners. What you wrote stays in its projects as written by a deleted "
            "account; redact it first if you want it gone.\n\n"
            f"Take your data with you first: {export_url(public_url)}\n\n"
            f"Confirm the deletion: {public_url}/mail/account-deletion/{token}\n\n"
            "The link is valid for 24 hours and works once. Nothing changes until you "
            "confirm. If this was not you, change your password: that withdraws the "
            f"request. Your sessions: {public_url}/account/security/sessions\n"
        ),
    )


# --- the link (§2.9 step 2, §18.6) ----------------------------------------------------------


def _alive(conn: Connection, signing_key: bytes | None, token: str, *, lock: bool) -> Any:
    """The pending request the token names, or None for every link that does not work:
    not ours, another purpose, withdrawn, replaced, used or expired — never which."""
    payload = tokens.read(signing_key, token)
    if payload is None or payload.get("p") != PURPOSE or not isinstance(payload.get("n"), str):
        return None
    query = select(t.account_deletion).where(
        t.account_deletion.c.id == _digest(payload["n"]),
        t.account_deletion.c.human_id == str(payload.get("h")),
        t.account_deletion.c.live.is_(True),
    )
    row = conn.execute(query.with_for_update() if lock else query).first()
    if row is None or row.used_at is not None or clock.now() >= row.expires_at:
        return None
    return row


def page(conn: Connection, signing_key: bytes | None, token: str) -> Any:
    """What the link's `GET` shows: the human whose request it is, or None. Writes nothing."""
    row = _alive(conn, signing_key, token, lock=False)
    if row is None:
        return None
    human = conn.execute(select(t.human).where(t.human.c.id == row.human_id)).one()
    return None if human.deleted_at is not None else human


def confirm(conn: Connection, hub: Settings, token: str) -> str | None:
    """The link's `POST`: delete the account the token names. Returns `deleted`, the
    refusal's code (`namespace_owner`, `last_instance_admin`: nothing is deleted and the
    link keeps working), or None for a link that does not work. Must run inside
    `events.transaction`: the removals it reuses defer work to the commit."""
    payload = tokens.read(hub.mail.signing_key, token)
    if payload is None or payload.get("p") != PURPOSE:
        return None
    human_id = str(payload.get("h"))
    # The account's lock before any other (`write_guard`): every transaction of the
    # human's own calls (a newer request, a password or address change), an address's
    # confirmation link and the mail links of a password reset, the daily cap's unlock and
    # an admin's second-factor reset hold it shared before their first lock, so each either
    # commits before this one (and this link may be dead) or waits for it. The human row needs
    # no lock of its own here: ordinary work locks it after project locks, and taking
    # it before the projects would invert that order.
    lock_account(conn, human_id)
    human = conn.execute(select(t.human).where(t.human.c.id == human_id)).first()
    if human is None or human.deleted_at is not None:
        return None
    row = _alive(conn, hub.mail.signing_key, token, lock=True)
    if row is None:
        return None
    # The organisations before any project, in the order of their ids (§6.26): a promotion or
    # a transfer into an organisation takes the same order. Then every project the deletion
    # locks later, the namespace's among them, before the re-check: a state change takes the
    # same lock, so a reopen commits first (and this refuses) or waits.
    lock_first(conn, human.id)
    refusal = blocker(conn, human.id)
    if refusal is not None:
        return refusal.code
    used = conn.execute(
        update(t.account_deletion)
        .where(t.account_deletion.c.id == row.id, t.account_deletion.c.live.is_(True))
        .values(live=None, used_at=clock.now())
    ).rowcount
    if used != 1:
        return None  # another POST of the same link won
    delete_account(conn, hub, human.id)
    return "deleted"


# --- what deletion does (§2.9) ------------------------------------------------------------------


def delete_account(conn: Connection, hub: Settings, human_id: str) -> None:
    """Delete the account in the caller's transaction, in the order §2.9 lists, each part
    through the code that already does it elsewhere. For the other owners' chat-access history
    it is one write (§9.6, "History"): one item per entry it narrows or deletes, written once
    it is done, and none for the account's own, whose history goes with it."""
    with chat_access_history.one_write(conn, leaving=human_id):
        _delete_account(conn, hub, human_id)


def _delete_account(conn: Connection, hub: Settings, human_id: str) -> None:
    from maity_hub.routes import runners as runner_routes
    from maity_hub.routes.agents import delete_profile

    now = clock.now()
    # Its runners, as `DELETE /runners/{id}` with `agents: stop` (§15.3): placements
    # closed, the agents' credentials revoked at once, the runner credential revoked. Each
    # live credential is locked before its runner, as the runner's own calls take them.
    for runner in runners.lock(
        conn, t.runner.c.owner_id == human_id, t.runner.c.removed_at.is_(None)
    ):
        runner_routes.remove(
            conn, runner.id, agents="stop", instance_rule=hub.on_runner_revoke, by=human_id
        )
    # Its unused runner enrollments (§15.2) and agent joins (§3.1).
    conn.execute(
        update(t.runner_enrollment)
        .where(
            t.runner_enrollment.c.created_by == human_id,
            t.runner_enrollment.c.used_at.is_(None),
            t.runner_enrollment.c.burned_at.is_(None),
            t.runner_enrollment.c.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )
    conn.execute(
        update(t.join_link)
        .where(
            t.join_link.c.created_by == human_id,
            t.join_link.c.placement_id.is_(None),  # a runner's pickup (§15.9) is not one
            t.join_link.c.used_at.is_(None),
            t.join_link.c.burned_at.is_(None),
            t.join_link.c.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )
    # Placements it created whose membership is not made yet (§15.6): closed at once,
    # as the runner never ran an agent for them; an open consent request withdrawn.
    for placement in placements.active_rows(
        conn, t.placement.c.created_by == human_id, t.placement.c.membership_id.is_(None)
    ):
        lock_project(conn, placement.project_id)
        placements.withdraw_open_request(conn, placement, "the account was deleted", None)
        placements.close_now(conn, placements.row(conn, placement.id), "removed", None, human_id)
    # Invitations it issued that are still open (§3.4).
    for invitation in conn.execute(
        select(t.invitation)
        .where(t.invitation.c.created_by == human_id)
        .order_by(t.invitation.c.created_at, t.invitation.c.id)
    ).all():
        if invitations.state(invitation, now) == "open":
            lock_project(conn, invitation.project_id)
            invitations.void(conn, invitation, HUB)
    # A held decision goes back to the admins while its membership still names it.
    _return_held(conn, human_id)
    # Its agents' agent chats close with `account_deleted` (§2.9, §9.8), before the profiles
    # go, whose deletion would close them with another reason; one whose other owner is
    # deleted already is removed.
    from maity_hub import agent_chats

    agent_chats.account_deleted(conn, human_id)
    # Its agent profiles, as §6.3 deletes one with `cascade` (§19.1).
    owned = _ids(
        conn,
        select(t.agent_profile.c.id)
        .where(t.agent_profile.c.owner_id == human_id)
        .order_by(t.agent_profile.c.id)
        .with_for_update(),
    )
    for agent_id in _ids(
        conn,
        select(t.agent_profile.c.id).where(
            t.agent_profile.c.id.in_(owned), t.agent_profile.c.deleted_at.is_(None)
        ),
    ):
        delete_profile(
            conn, agent_id, actor_in=lambda _project_id: HUB, by=human_id, credential_id=None,
            via=None,
        )  # fmt: skip
    from maity_hub import cross_chats

    cross_chats.remove_owned(conn, human_id)
    # Every profile's git identity and soul with its versions go, the tombstones of
    # profiles deleted before included: §6.3 keeps those, the account's deletion not.
    if owned:
        conn.execute(
            update(t.agent_profile)
            .where(t.agent_profile.c.id.in_(owned))
            .values(git_name=None, git_email=None)
        )
        conn.execute(delete(t.soul_version).where(t.soul_version.c.agent_id.in_(owned)))
        conn.execute(delete(t.soul).where(t.soul.c.agent_id.in_(owned)))
        _forget_soul_texts(conn, owned)
        # Every profile's public note goes too (§2.9); `delete_profile` above dropped those of
        # the live profiles already, and a tombstone keeps none (§6.3).
        conn.execute(delete(t.public_note).where(t.public_note.c.agent_id.in_(owned)))
        conn.execute(
            delete(t.public_note_pending).where(t.public_note_pending.c.agent_id.in_(owned))
        )
        from maity_hub import public_note

        # And every copy of a note's text in the profiles' requests, a tombstone's included.
        public_note.forget_texts(conn, owned)
    # Its memberships in organisations end (§2.9, §6.26); the check that it is nobody's last
    # owner is `blocker`, made under the organisations' locks. Before the project memberships
    # end: the `member_updated` of a seat the hub kept must not say `org_owner`.
    from maity_hub import org_invitations, project_names

    org_invitations.withdraw_by_inviter_everywhere(conn, human_id, "inviter_deleted")
    project_names.withdraw_started_by(conn, human_id, "initiator_deleted")
    conn.execute(delete(t.org_member).where(t.org_member.c.human_id == human_id))
    # A project's block of this person exists for this account alone, and a new account is a
    # new human: the rows go (§3.1; the lead's ruling of 2026-11-30, seq 249900). A block this
    # person set on someone else stays, the project's decision, its `blocked_by` resolving to
    # the deleted account as every actor column does (§2.9).
    conn.execute(delete(t.outsider_setting).where(t.outsider_setting.c.human_id == human_id))
    _off_restricted_lists(conn, human_id, owned)
    _leave_projects(conn, human_id)
    _forget_confirmations(conn, human_id)
    # The personal requests last, once removing the profiles cannot file another.
    _withdraw_personal(conn, human_id)
    _end_access(conn, hub, human_id)
    _remove_person(conn, human_id, hub.secret_key)
    public_pages.touch(conn, "person", human_id)  # a deleted person has no page (§16.9)


def _forget_soul_texts(conn: Connection, owned: list[str]) -> None:
    """The copies of a soul's text in requests go with the soul (§19.1, §2.9): the owner's
    notices of the agents' versions (`soul_change`'s old and new text and diff) and the soul
    proposals' text, whatever their state, seen, answered or open, so no deleted soul
    survives in a request row. The rows stay, as the rest of the account's requests do."""
    from maity_hub import memory

    rows = conn.execute(
        select(t.request.c.id, t.request.c.proposal).where(
            t.request.c.to_profile.in_(owned), t.request.c.proposal.is_not(None)
        )
    ).all()
    for row in rows:
        scrubbed = memory.without_soul_text(row.proposal or {})
        if scrubbed is not None:
            conn.execute(
                update(t.request).where(t.request.c.id == row.id).values(proposal=scrubbed)
            )


def _ids(conn: Connection, query: Any) -> list[str]:
    return [str(found) for found in conn.execute(query).scalars().all()]


def _withdraw_personal(conn: Connection, human_id: str) -> None:
    """Its open personal requests are withdrawn (§7), the last ones of the account.

    An open cross-owner `reports_to` pair (§6.2, `cross_owner`) is withdrawn before this,
    whichever side the account is on: the deletion removes every membership of the account
    and of its agents (`delete_profile`, `_leave_projects`, both through `apply_remove`), and
    removing the subordinate or the boss of a pair withdraws both of its requests
    (`cross_owner.withdraw_for_member`, reason `member_removed`). The loop below catches any
    other request still open to the account."""
    from maity_hub import org_invitations
    from maity_hub.routes.requests import close_request

    # An organisation's invitations to the human first: they have no project to lock (§6.26).
    org_invitations.withdraw_for_human(conn, human_id, "invitee_deleted")
    # A project's invitations by handle to the human are voided, their requests with them
    # (§3.4), before the requests left over are withdrawn below.
    invitations.invitee_deleted(conn, human_id)
    for request_id in _ids(
        conn,
        select(t.request.c.id)
        .where(
            t.request.c.personal.is_(True),
            t.request.c.to_human == human_id,
            t.request.c.status == "open",
        )
        .order_by(t.request.c.created_at, t.request.c.id),
    ):
        project_id = conn.execute(
            select(t.request.c.project_id).where(t.request.c.id == request_id)
        ).scalar_one()
        if project_id is not None:
            lock_project(conn, project_id)
        close_request(conn, request_id, "withdrawn", None, reason="the account was deleted")


def _return_held(conn: Connection, human_id: str) -> None:
    """A `decision` request one of its memberships, or one of its agents', holds after a
    forward or a claim goes back to the admins (`holder: trust:admin`, §7), or to its
    addressee if an owner's round filed it (§20.7)."""
    from maity_hub.routes.requests import return_held

    for request_id in _ids(
        conn,
        select(t.request.c.id)
        .where(t.request.c.id.in_(_held(human_id)))
        .order_by(t.request.c.created_at, t.request.c.id),
    ):
        return_held(conn, request_id, human_id, "the holder's account was deleted")


def _held(human_id: str) -> Any:
    """The open requests one of the human's memberships, or one of their agents', holds.

    A holder is always a member of the request's project (a forward or a claim names one
    there), so the requests are looked for in those memberships' projects first, on
    `ix_request_project_status`, not over every request."""
    agents = select(t.agent_profile.c.id).where(t.agent_profile.c.owner_id == human_id)
    theirs = (t.membership.c.human_id == human_id) | t.membership.c.agent_id.in_(agents)
    mine = select(t.membership.c.id).where(theirs)
    projects = select(t.membership.c.project_id).where(theirs)
    return select(t.request.c.id).where(
        t.request.c.project_id.in_(projects),
        t.request.c.status == "open",
        t.request.c.holder_member.in_(mine),
    )


def _off_restricted_lists(conn: Connection, human_id: str, owned: list[str]) -> None:
    """The account leaves the private lists of the restricted-text events (§2.9, §6.4): its
    memberships' and its agents', the ended ones included. The events stay as written."""
    mine = select(t.membership.c.id).where(
        (t.membership.c.human_id == human_id) | t.membership.c.agent_id.in_(owned)
    )
    conn.execute(
        delete(t.restricted_event_list).where(t.restricted_event_list.c.membership_id.in_(mine))
    )


def _leave_projects(conn: Connection, human_id: str) -> None:
    """Every membership ends as a removal does (§6.2), with the hub as actor. The
    namespace check of a removal does not apply: an open project of the namespace
    refused the deletion already, and in an archived one the last owner may go."""
    from maity_hub.routes.members import Change, apply_remove

    for membership_id in (
        conn.execute(
            select(t.membership.c.id)
            .where(t.membership.c.human_id == human_id, t.membership.c.active.is_(True))
            .order_by(t.membership.c.id)
        )
        .scalars()
        .all()
    ):
        target = conn.execute(select(t.membership).where(t.membership.c.id == membership_id)).one()
        project = lock_project(conn, target.project_id)
        apply_remove(conn, Change(project, HUB, human_id, human_id, None, None), target)


def _forget_confirmations(conn: Connection, human_id: str) -> None:
    """The repositories it confirmed are not confirmed any more: their grants end with the
    account (§11.4); another owner of the organisation confirms again. Nothing read with those
    grants is answered after the deletion: each project's reads are forgotten, now and again
    after the commit (`wakeups.forget_repository_everywhere`). These are every project the
    account's grants served, as a grant counts only for the human who confirmed."""
    for project_id in _ids(
        conn,
        select(t.project.c.id)
        .where(t.project.c.repository_confirmed_by == human_id)
        .order_by(t.project.c.id),
    ):
        lock_project(conn, project_id)
        conn.execute(
            update(t.project)
            .where(t.project.c.id == project_id, t.project.c.repository_confirmed_by == human_id)
            .values(repository_owner_confirmed=False, repository_confirmed_by=None)
        )
        wakeups.forget_repository_everywhere(conn, project_id)
    # The GitLab tokens it set go with it (§2.9, §17.4.1): a credential the account gave, which
    # no read may use any more, as a token counts only for the human named in `confirmed_by`.
    for project_id in forge_project_tokens.set_by_human(conn, human_id):
        lock_project(conn, project_id)
        gone = conn.execute(
            delete(t.forge_project_token).where(
                t.forge_project_token.c.project_id == project_id,
                t.forge_project_token.c.set_by == human_id,
            )
        ).rowcount
        if gone:  # as `remove`: an event only for a row this deletion removed
            # `by: null`, as every event the deletion writes names no actor (`HUB`): the hub's
            # own change, never a pointer at the deleted account.
            forge_project_tokens.changed(conn, project_id, "removed", HUB, None)


def _end_access(conn: Connection, hub: Settings, human_id: str) -> None:
    """Every session and device code ends; the second factor, its recovery codes, reset
    links and the device cookies' values go; the forge links with their state and token
    and the pending sign-in links go, with the day's count of wrong codes (§2.9, §11.4,
    §2.6.3); the pending mail to the account is dropped (§18.7)."""
    sessions.end_where(conn, t.human_session.c.human_id == human_id, ENDED_BY)
    installations = list(
        conn.execute(
            select(t.forge_link.c.installation_id).where(t.forge_link.c.human_id == human_id)
        ).scalars()
    )
    conn.execute(delete(t.forge_link_state).where(t.forge_link_state.c.human_id == human_id))
    conn.execute(delete(t.forge_token).where(t.forge_token.c.human_id == human_id))
    # The forge write credentials with their tokens, their assignments and the defaults
    # (§11.8), no record: the account goes. The assignments and defaults first, which name them.
    forge_identity.forget_human(conn, human_id)
    conn.execute(delete(t.forge_credential).where(t.forge_credential.c.human_id == human_id))
    # The decision model with its sealed key and endpoint (§11.9), no record: the account goes.
    conn.execute(delete(t.decision_model).where(t.decision_model.c.human_id == human_id))
    conn.execute(delete(t.forge_link).where(t.forge_link.c.human_id == human_id))
    if hub.github_app is not None:  # an installation's cached token, as an unlink drops it
        for installation_id in installations:
            wakeups.forget_token_everywhere(conn, hub.github_app, installation_id)
    conn.execute(delete(t.email_sign_in).where(t.email_sign_in.c.human_id == human_id))
    # Its identity links go: the provider accounts stay untouched at the provider (§2.11.4).
    conn.execute(delete(t.sign_in_identity).where(t.sign_in_identity.c.human_id == human_id))
    conn.execute(
        delete(t.sign_in_identity_unlinked).where(
            t.sign_in_identity_unlinked.c.human_id == human_id
        )
    )
    # The instance admin's limits for this account (§16.5.1) go with it; who set a limit on
    # another account or a project stays, as with an instance setting.
    conn.execute(delete(t.limit_override).where(t.limit_override.c.human_id == human_id))
    conn.execute(delete(t.email_sign_in_day).where(t.email_sign_in_day.c.human_id == human_id))
    # The day's wrong second-factor codes (§2.8.6).
    conn.execute(delete(t.second_factor_day).where(t.second_factor_day.c.human_id == human_id))
    # Open reset links and the day's wrong codes at resets (§2.10).
    conn.execute(delete(t.password_reset).where(t.password_reset.c.human_id == human_id))
    conn.execute(
        delete(t.password_reset_wrong).where(t.password_reset_wrong.c.human_id == human_id)
    )
    conn.execute(
        update(t.device_code)
        .where(
            t.device_code.c.human_id == human_id,
            t.device_code.c.status.in_(("waiting", "redeemed", "approved")),
        )
        .values(status="denied")
    )
    conn.execute(delete(t.recovery_code).where(t.recovery_code.c.human_id == human_id))
    conn.execute(delete(t.second_factor_reset).where(t.second_factor_reset.c.human_id == human_id))
    conn.execute(delete(t.second_factor).where(t.second_factor.c.human_id == human_id))
    conn.execute(delete(t.human_device).where(t.human_device.c.human_id == human_id))
    conn.execute(delete(t.known_source).where(t.known_source.c.human_id == human_id))
    conn.execute(delete(t.campaign_origin).where(t.campaign_origin.c.human_id == human_id))
    conn.execute(delete(t.conversation_pin).where(t.conversation_pin.c.human_id == human_id))
    contacts.forget(conn, human_id)  # both ways (§6.29)
    # That the account invited a person by handle once, or was invited once (§3.4).
    once = t.invitation_once.c
    conn.execute(
        delete(t.invitation_once).where(
            (once.inviter_id == human_id) | (once.invitee_id == human_id)
        )
    )
    chat_access.forget_human(conn, human_id)  # the lists, and every entry naming them (§9.6)
    conn.execute(
        delete(t.conversation_meat_proxy).where(t.conversation_meat_proxy.c.human_id == human_id)
    )
    # What the sessions and device codes said about the browser goes with them; the
    # addresses went when each ended (`sessions.end_where`).
    conn.execute(
        update(t.human_session)
        .where(t.human_session.c.human_id == human_id)
        .values(browser=None, os=None, ip=None, source=None, next=None)
    )
    conn.execute(
        update(t.device_code)
        .where(t.device_code.c.human_id == human_id)
        .values(ip=None, user_agent=None, browser=None, os=None, next=None)
    )
    # Pending mail to the account is dropped (§18.7).
    conn.execute(
        update(t.mail_outbox)
        .where(
            t.mail_outbox.c.human_id == human_id,
            t.mail_outbox.c.status.in_(("waiting", "sending")),
        )
        .values(status="dropped")
    )


def _remove_person(conn: Connection, human_id: str, secret_key: bytes | None) -> None:
    """The address, picture, languages, preferences and notification settings go, with
    the account's own records and its declared limit; the row stays with `deleted_at`,
    its handle taken for good (§2.9). The row is written last: ordinary work locks it
    after project locks (account records), and so does the deletion; what the removals
    wrote into events before it is shaped when read (`deleted_accounts.shape_deleted`). The public
    profile goes with the row's other personal text and its page with `touch` after it (§16.9). Its
    aliases (§6.24) stay with the row, as its handle does: both stay taken."""
    known = _addresses(conn, human_id)
    _forget_mail(conn, human_id, known)  # its pending registrations go here too
    addresses.forget_locks(conn, secret_key, known)
    for table in (
        t.notification_settings,  # the address, the language, the mail settings
        t.unconfirmed_account,  # an unconfirmed address and its link (§2.11.4)
        t.preferences_version,
        t.preferences,
        t.mail_item_sent,
        t.notification_mail_state,
        t.notification_read,
        t.notification_position,
        t.notification_recipient,  # which messages may notify them (§18.1)
        t.account_record,  # sign-ins with their addresses and browsers, address changes
        t.not_listening_seen,  # what the human answered `seen` to in the digest (§5.3)
        t.chat_access_history,  # the history of their lists, after every write to them (§9.6)
    ):
        conn.execute(delete(table).where(table.c.human_id == human_id))
    # The account's own briefing texts and their versions (§6.28) go; a project's texts the
    # person wrote stay the project's, their writer shown as a deleted person, as a
    # membership's `briefing_by` is.
    for table in (t.briefing_hold, t.briefing_text_version, t.briefing_text):
        # A hold that kept one of them goes too: the version it named is gone.
        conn.execute(delete(table).where(table.c.scope == "account", table.c.scope_id == human_id))
    avatars.remove_all(conn, human_id)
    conn.execute(
        update(t.account_registration)
        .where(t.account_registration.c.human_id == human_id)
        .values(address=None, address_normalized=None, source_ip=None)
    )
    conn.execute(
        update(t.human)
        .where(t.human.c.id == human_id)
        .values(
            display_name=DELETED_NAME,
            password_hash=NO_PASSWORD,
            limit_until=None,
            limit_since=None,
            limit_reason=None,
            limit_show_reason_in=None,
            public_profile=False,  # the profile and its page are deleted with the person (§2.9)
            public_bio=None,
            website=None,  # the person's links go with the profile (§16.9, §2.9)
            social=None,
            links_visible="private",  # the column's default: as if never chosen
            public_stats=False,
            public_agents="public_projects",
            # Every public switch of a deleted account ends off, whatever its default on a new
            # account: what the person said of themselves (§5.2 "Meat proxy") and whether public
            # pages name them online (§16.9). public_presence starts true on a new row; off here,
            # so no later use of it can make a deleted person show anywhere.
            meat_proxy_lead=False,
            meat_proxy_hands=False,
            public_presence=False,
            interface_language=None,
            start_tabs=None,  # project ids only, but the person's choice (§5.1)
            starred=None,  # the public projects the person kept (§5.1 "Stars", §2.9)
            first_steps=None,  # where the person's first steps stood (§5.1 "First steps")
            seen_release=None,  # the newest release the person had seen (§5.1 "Seen release")
            experiment_notice_understood_at=None,  # the person's own confirmation (§5.1)
            broadcasts=None,  # the owner's choice of hub broadcasts (§16.12)
            discuss_first=False,  # the person's "discuss first" switch (§19.4), its default
            deleted_at=clock.now(),
        )
    )


def _addresses(conn: Connection, human_id: str) -> set[str]:
    """Every address the hub holds for the account, normalized: the verified one, one
    waiting for its link, a held change, the registration's."""
    found: set[str] = set()
    settings = conn.execute(
        select(t.notification_settings).where(t.notification_settings.c.human_id == human_id)
    ).first()
    if settings is not None:
        held = (settings.address_change or {}).get("address")
        found.update(a for a in (settings.address, settings.pending_address, held) if a)
    registered = conn.execute(
        select(t.account_registration.c.address).where(
            t.account_registration.c.human_id == human_id
        )
    ).scalar()
    if registered:
        found.add(registered)
    return {addresses.normalized(a) for a in found}


def _forget_mail(conn: Connection, human_id: str, known: set[str]) -> None:
    """No mail row keeps the person (§2.9): every outbox row of the account, and every
    row sent to one of its addresses (an invitation, a registration's link), loses its
    recipient, subject, text and headers, whatever its status; kind, status, times and
    attempts stay for the counters. `mail_delivery` holds no address. Pending
    registrations of those addresses go, and so do sign-up drafts (§2.11.3, which store the
    address normalized), and so does the address on an invitation the account used: it was
    bound to this person."""
    mine = t.mail_outbox.c.human_id == human_id
    if known:
        mine = mine | func.lower(func.trim(t.mail_outbox.c.recipient)).in_(known)
    conn.execute(
        update(t.mail_outbox).where(mine).values(recipient="", subject="", body="", headers={})
    )
    if known:
        conn.execute(
            delete(t.pending_registration).where(
                t.pending_registration.c.address_normalized.in_(known)
            )
        )
        conn.execute(delete(t.oauth_signup).where(t.oauth_signup.c.address.in_(known)))
    conn.execute(
        update(t.invitation)
        .where(t.invitation.c.used_by == human_id, t.invitation.c.address.is_not(None))
        .values(address=None, address_normalized=None)
    )
