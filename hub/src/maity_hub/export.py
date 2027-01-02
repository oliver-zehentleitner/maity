"""A human's own data as one JSON document: `GET /me/export` (docs/api.md §2.9).

The export holds what is about the caller or written by them, and nothing that is only
another person's. Another person's text appears only as the title of the thing the
caller's own entry belongs to (a card, a request, a group chat), and only where the
caller may still read that thing now; otherwise the id alone. Redacted content is
exported as redacted: the tombstone's time and redactor, its reason only when the
caller redacted it themselves.

Never in it: a password hash, a session's cookie value or CSRF token, a credential or
its verifier, a join or enrollment token, a code hash, a nonce, a second factor's secret
or recovery code. What the document shows is picked field by field; where a row is read
whole for the hub's own read rules (`inbox.may_read`), only named fields leave it.

The account carries its handle aliases (§6.24), oldest first, retired ones included; an
agent profile's are not in §2.9's list and stay out. Daily usage totals (§15.15) come once
§15.15 exists: this hub keeps no usage yet.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, Connection, and_, or_, select

from maity_hub import (
    avatars,
    chat_access,
    chat_access_history,
    claim_requests,
    clock,
    contacts,
    cross_chats,
    decision_model_store,
    first_steps,
    forge_credentials,
    group_chats,
    handles,
    inbox,
    maintenance,
    namespace,
    own_settings,
    reports,
    restricted,
    stars,
    start_tabs,
)
from maity_hub import tables as t
from maity_hub.access import Membership
from maity_hub.auth import second_factor
from maity_hub.chunks import chunks
from maity_hub.clock import ts
from maity_hub.config import Settings
from maity_hub.member_views import git_identity
from maity_hub.notifications import preferences as notification_preferences
from maity_hub.notifications import records, security_events
from maity_hub.principals import principal_ids

FORMAT = 1


def build(
    conn: Connection, human_id: str, now: datetime, hub: Settings | None = None
) -> dict[str, Any]:
    """The document. `hub`, the instance's settings, is what the decision model's status and
    threshold in effect are read against (§11.9); `GET /me/export` passes it, and a caller
    that reads another part of the document alone may leave it out (`decision_model` null)."""
    human = conn.execute(select(t.human).where(t.human.c.id == human_id)).one()
    mine = _memberships(conn, human_id)
    my_ids = {row.id for row in mine}
    readers = _readers(conn, mine)
    answered = _answers(conn, human_id, mine)
    project_ids = {row.project_id for row in mine} | {row.project_id for row in answered}
    names = namespace.full_names(conn, project_ids)
    agents = _agent_profiles(conn, human_id)
    agent_memberships = _agent_memberships(conn, [a.id for a in agents])
    member_ids = principal_ids(
        conn,
        [row.reports_to for row in mine] + [row.reports_to for row in agent_memberships],
    )
    titles = _Titles(conn, human_id, readers)
    member_project_ids = sorted({row.project_id for row in mine})
    return {
        "format": FORMAT,
        "exported_at": clock.rfc3339(now),
        "account": _account(conn, human),
        "sessions": _sessions(conn, human_id),
        # Linked sign-in provider identities (§2.11.6): provider, provider_user_id, login, dates.
        "identities": _identities(conn, human_id),
        # The state only, never the secret or a recovery code (§2.9, §2.8).
        "second_factor": {
            "enrolled": second_factor.enrolled(second_factor.factor_of(conn, human_id)),
            "recovery_codes_left": second_factor.recovery_codes_left(conn, human_id),
        },
        "forge_links": _forge_links(conn, human_id),
        "forge_credentials": _forge_credentials(conn, human_id),
        # The stored model as `GET` shows it, without `available`; never the key or the
        # endpoint (§2.9, §11.9). Null when none is stored.
        "decision_model": (
            decision_model_store.exported(conn, hub, human_id) if hub is not None else None
        ),
        "organisations": _organisations(conn, human_id),
        "abuse_reports": _abuse_reports(conn, human_id),
        # While the hub still keeps it, null otherwise: it ends with the first agent exchange or
        # after 30 days (§16.7.2).
        "campaign_origin": _campaign_origin(conn, human_id),
        "conversation_meat_proxy": _conversation_meat_proxy(conn, human_id),
        "organisation_invitations": _org_invitations(conn, human_id),
        "runners": _runners(conn, human_id),
        "agent_profiles": _agent_views(conn, agents, agent_memberships, names, member_ids),
        # A project or request is named in these two only where the account is a member of
        # that project now (`readers`, its active memberships); elsewhere the kind alone.
        "preferences_versions": _preferences_versions(conn, human_id, set(readers)),  # §19.4
        "briefing_versions": _briefing_versions(conn, human_id),  # §6.28, the account's texts
        "memberships": [_membership_view(row, names, member_ids) for row in mine],
        "account_records": _account_records(conn, human_id, readers),  # §18.1
        # What they issued: metadata and their own note or briefing, never a token, code or
        # the hash of one (§2.9, §3.4, §3.1).
        "invitations": _invitations(conn, human_id),
        "join_links": _join_links(conn, human_id),
        "memory_entries": _memory_entries(conn, my_ids),  # §19.2, what they wrote
        "messages": _messages(conn, member_project_ids, my_ids, names, titles, chat=False),
        # Also those written as the owner outside the project of an agent with trust `outside`
        # in its direct conversation (§9.1), which only their agents' projects can hold.
        "chat_messages": _messages(
            conn,
            sorted(set(member_project_ids) | {row.project_id for row in agent_memberships}),
            my_ids,
            names | namespace.full_names(conn, {row.project_id for row in agent_memberships}),
            titles,
            chat=True,
        ),
        # Every verdict they gave (§9.7), also as an owner reading a chat along from outside
        # the project, which only their agents' projects can hold.
        "chat_verdicts": _chat_verdicts(
            conn,
            sorted(set(member_project_ids) | {row.project_id for row in agent_memberships}),
            my_ids,
            human_id,
            titles,
        ),
        "requests_asked": _requests_asked(conn, member_project_ids, my_ids, names, titles),
        "answers_given": [_answer_view(row, names, titles) for row in answered],
        "cards_created": _cards_created(conn, member_project_ids, my_ids, names, titles),
        "card_reports": _card_reports(conn, member_project_ids, my_ids, names, titles),
        "card_approvals": _card_approvals(conn, member_project_ids, my_ids, names, titles),
        "card_notes": _card_notes(conn, my_ids, names, titles),
        "jour_fixe_answers": _jour_fixe_answers(conn, my_ids, names, human_id),
        "pinned_conversations": _pinned_conversations(conn, human_id),
        **contacts.exported(conn, human_id),  # `contacts`, `contact_of` (§6.29)
        "chat_access": chat_access.exported(conn, human_id),  # `{allow, deny}` (§9.6)
        "chat_access_history": chat_access_history.exported(conn, human_id),  # §9.6, oldest first
        "restricted_texts": _restricted_texts(conn, readers, names),
        "cross_chats": cross_chats.export_of(conn, human_id),
    }


# --- helpers ---------------------------------------------------------------------------


def _redaction(mark: Any, human_id: str) -> dict[str, Any]:
    """§8.5's tombstone as the export shows it: the reason only when it is the caller's."""
    mark = mark if isinstance(mark, dict) else {}
    own = mark.get("by") == human_id
    return {
        "at": mark.get("at"),
        "by": mark.get("by"),
        "reason": mark.get("reason") if own else None,
    }


class _Titles:
    """Another person's text, as a title, where the caller may still read it now.

    `readers` holds the caller's active human membership per project. Each lookup reads
    the rows it needs once, in batches, and keeps them."""

    def __init__(self, conn: Connection, human_id: str, readers: dict[str, Membership]) -> None:
        self.conn = conn
        self.human_id = human_id
        self.readers = readers
        self._cards: dict[str, Any] = {}
        self._requests: dict[str, Any] = {}
        self._conversations: dict[tuple[str, str], str | None] = {}

    def load_cards(self, card_ids: Iterable[str | None]) -> None:
        wanted = {i for i in card_ids if i and i not in self._cards}
        for chunk in chunks(wanted):
            rows = self.conn.execute(
                select(t.card.c.id, t.card.c.project_id, t.card.c.title).where(
                    t.card.c.id.in_(chunk)
                )
            ).all()
            self._cards.update({row.id: row for row in rows})

    def card(self, card_id: str | None) -> dict[str, Any] | None:
        if card_id is None:
            return None
        self.load_cards([card_id])
        row = self._cards.get(card_id)
        mine = self.readers.get(row.project_id) if row is not None else None
        readable = row is not None and mine is not None and mine.may("project:read")
        return {"id": card_id, "title": row.title if readable and row is not None else None}

    def load_requests(self, rows: Iterable[Any]) -> None:
        self._requests.update({row.id: row for row in rows})

    def request(self, request_id: str) -> dict[str, Any]:
        row = self._requests.get(request_id)
        if row is None:
            row = self.conn.execute(select(t.request).where(t.request.c.id == request_id)).first()
            self._requests[request_id] = row
        readable = False
        if row is not None:
            if row.personal and row.to_human == self.human_id:
                readable = True  # `GET /requests/{id}` (§7)
                if row.claim_notice is not None:
                    # A claim request's notice reads as its view does, on the read rights
                    # now (§6.5, "The outside owner's notice").
                    shown = claim_requests.shown_notice(self.conn, row)
                    return {"id": request_id, "title": shown["title"]}
            else:
                mine = self.readers.get(row.project_id)
                readable = mine is not None and inbox.may_read(self.conn, row, mine)
        return {"id": request_id, "title": row.title if readable and row is not None else None}

    def conversation(self, project_id: str, conversation_id: str) -> dict[str, Any]:
        """A direct chat has no title; a group chat's is shown while the caller is in it
        or reads it along (§9.2)."""
        if not group_chats.is_group(conversation_id):
            return {"id": conversation_id, "title": None}
        key = (project_id, conversation_id)
        if key not in self._conversations:  # one read per chat, however many messages
            mine = self.readers.get(project_id)
            title = None
            if mine is not None and group_chats.access(self.conn, conversation_id, mine):
                title = self.conn.execute(
                    select(t.conversation.c.title).where(t.conversation.c.id == conversation_id)
                ).scalar()
            self._conversations[key] = title
        return {"id": conversation_id, "title": self._conversations[key]}


# --- the account -----------------------------------------------------------------------


def _account(conn: Connection, human: Any) -> dict[str, Any]:
    settings = notification_preferences.view(conn, human.id, mail_available=False)
    email = dict(settings["email"])
    addresses = []
    if email.get("address"):
        addresses.append(
            {
                "address": email["address"],
                "state": email["address_status"],
                "verified_at": email["verified_at"],
                "disabled_at": email["disabled_at"],
                "hard_failures": email["hard_failures"],
            }
        )
    if email.get("pending_address"):
        addresses.append(
            {
                "address": email["pending_address"],
                "state": "pending",
                "verified_at": None,
                "disabled_at": None,
                "hard_failures": 0,
            }
        )
    for key in ("address", "address_status", "verified_at", "pending_address"):
        email.pop(key, None)
    for key in ("disabled_at", "hard_failures"):
        email.pop(key, None)
    prefs = conn.execute(
        select(t.preferences.c.markdown, t.preferences.c.version, t.preferences.c.updated_at).where(
            t.preferences.c.human_id == human.id
        )
    ).first()
    return {
        "id": human.id,
        "handle": human.handle,
        # Every earlier handle the account gave up, oldest first; a retired one too (§6.24).
        "aliases": handles.aliases(conn, [human.id], include_retired=True)[human.id],
        "display_name": human.display_name,
        **avatars.state(conn, human.id),
        "account_status": human.account_status,
        "interface_language": human.interface_language,
        "created_at": ts(human.created_at),
        "registered_at": ts(human.registered_at),
        "last_login_at": ts(human.last_login_at),
        "terms": (
            {"version": human.terms_version, "accepted_at": ts(human.terms_accepted_at)}
            if human.terms_version is not None
            else None
        ),
        "experiment_notice_understood_at": ts(human.experiment_notice_understood_at),  # §5.1
        "discuss_first": human.discuss_first,  # §19.4, the person's switch
        "limit": (
            {
                "until": ts(human.limit_until),
                "since": ts(human.limit_since),
                "reason": human.limit_reason,
            }
            if human.limit_until is not None
            else None
        ),
        "addresses": addresses,
        "broadcasts": maintenance.choice(human.broadcasts),  # §16.12
        # The public profile's fields as the person set them (§16.9), whatever the page shows.
        "public_profile": human.public_profile,
        "public_presence": human.public_presence,
        "public_stats": human.public_stats,
        "public_agents": human.public_agents,
        "public_bio": human.public_bio,
        "website": human.website,
        "social": human.social or {},
        "links_visible": human.links_visible,
        "start_tabs": _start_tabs(conn, human.start_tabs),  # §5.1
        # §5.1 "Stars", as `GET /me` shows them: an entry hidden while its project is not public
        # would name a private project by its current name (hub/context/persistence.md c0e833f1).
        "starred": stars.visible_of(conn, human.id, human.starred),
        # §5.1 "First steps", as `GET /me` shows them: a project left reads as null.
        "first_steps": first_steps.visible(
            human.first_steps, start_tabs.memberships(conn, human.id)
        ),
        "seen_release": human.seen_release,  # §5.1 "Seen release", as `GET /me` shows it
        "preferences": (
            {
                "markdown": prefs.markdown,
                "version": prefs.version,
                "updated_at": ts(prefs.updated_at),
            }
            if prefs is not None
            else None
        ),
        "notification_settings": {
            "browser": settings["browser"],
            "email": email,
            "not_listening": settings["not_listening"],
        },
    }


def _start_tabs(conn: Connection, stored: list[str] | None) -> list[dict[str, str]] | None:
    """The start tabs as stored, in order, each with the project's current full name. Only a
    project that no longer exists is left out; one the human has left stays, as it is what the
    hub keeps, while `GET /me` shows current memberships only (§5.1)."""
    if stored is None:
        return None
    names = namespace.full_names(conn, list(stored))
    return [{"id": pid, "full_name": names[pid]} for pid in stored if pid in names]


def _sessions(conn: Connection, human_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        select(
            t.human_session.c.public_id,
            t.human_session.c.method,
            t.human_session.c.browser,
            t.human_session.c.os,
            t.human_session.c.created_at,
            t.human_session.c.last_seen_at,
            t.human_session.c.ended_at,
            t.human_session.c.ended_by,
        )
        # A sign-in still owing its second step is no session yet (§2.8.2).
        .where(
            t.human_session.c.human_id == human_id,
            t.human_session.c.sign_in_complete.is_(True),
        ).order_by(t.human_session.c.created_at, t.human_session.c.public_id)
    ).all()
    return [
        {
            "id": row.public_id,
            "method": row.method,
            "device": {"browser": row.browser, "os": row.os},
            "created_at": ts(row.created_at),
            "last_seen_at": ts(row.last_seen_at),
            "ended_at": ts(row.ended_at),
            "ended_by": row.ended_by,
        }
        for row in rows
    ]


def _organisations(conn: Connection, human_id: str) -> list[dict[str, Any]]:
    """The organisations the caller belongs to: handle, role, when they joined (§2.9, §6.26)."""
    rows = conn.execute(
        select(t.org.c.handle, t.org_member.c.role, t.org_member.c.joined_at)
        .join(t.org_member, t.org_member.c.org_id == t.org.c.id)
        .where(t.org_member.c.human_id == human_id, t.org.c.deleted_at.is_(None))
        .order_by(t.org_member.c.joined_at, t.org.c.id)
    ).all()
    return [{"handle": r.handle, "role": r.role, "joined": ts(r.joined_at)} for r in rows]


def _pinned_conversations(conn: Connection, human_id: str) -> list[dict[str, Any]]:
    """The chats the caller pinned (§9.3 "Pinned"): project, chat id, when."""
    rows = conn.execute(
        select(t.conversation_pin)
        .where(t.conversation_pin.c.human_id == human_id)
        .order_by(t.conversation_pin.c.pinned_at, t.conversation_pin.c.conversation_id)
    ).all()
    names = namespace.full_names(conn, {r.project_id for r in rows})
    return [
        {
            "project": names[r.project_id],
            "conversation_id": r.conversation_id,
            "pinned_at": ts(r.pinned_at),
        }
        for r in rows
    ]


def _identities(conn: Connection, human_id: str) -> list[dict[str, Any]]:
    """The sign-in provider identities linked to this account (§2.11.6)."""
    rows = conn.execute(
        select(t.sign_in_identity)
        .where(t.sign_in_identity.c.human_id == human_id)
        .order_by(t.sign_in_identity.c.linked_at, t.sign_in_identity.c.id)
    ).all()
    return [
        {
            "provider": row.provider,
            "provider_user_id": row.provider_user_id,
            "login": row.login,
            "linked_at": clock.rfc3339(row.linked_at),
            "last_used_at": (
                clock.rfc3339(row.last_used_at) if row.last_used_at is not None else None
            ),
        }
        for row in rows
    ]


def _campaign_origin(conn: Connection, human_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        select(t.campaign_origin).where(t.campaign_origin.c.human_id == human_id)
    ).first()
    if row is None:
        return None
    return {
        "variant": row.variant,
        "campaign": row.campaign,
        "registered_on": row.registered_at.date().isoformat(),
    }


def _conversation_meat_proxy(conn: Connection, human_id: str) -> list[dict[str, Any]]:
    """The person's own choice of the meat-proxy mode per conversation (§9.3)."""
    rows = conn.execute(
        select(t.conversation_meat_proxy)
        .where(t.conversation_meat_proxy.c.human_id == human_id)
        .order_by(
            t.conversation_meat_proxy.c.project_id, t.conversation_meat_proxy.c.conversation_id
        )
    )
    return [
        {
            "project_id": r.project_id,
            "conversation_id": r.conversation_id,
            "meat_proxy": bool(r.meat_proxy),
        }
        for r in rows
    ]


def _abuse_reports(conn: Connection, human_id: str) -> list[dict[str, Any]]:
    """The abuse reports the account filed, its agents' included (§16.8): what was reported,
    why, the caller's own text, status and action; never the copy of the target, which is
    the reported member's content, nor the instance admin's note."""
    rows = conn.execute(
        select(t.abuse_report)
        .where(t.abuse_report.c.account_id == human_id)
        .order_by(t.abuse_report.c.created_at, t.abuse_report.c.id)
    ).all()
    views = reports.own_views(conn, rows)
    return [{**view, "text": row.text} for row, view in zip(rows, views, strict=True)]


def _org_invitations(conn: Connection, human_id: str) -> list[dict[str, Any]]:
    """The invitations to organisations the caller sent: the organisation, the handle as they
    typed it, the role, how it stands and when; nothing of the request behind it (§2.9)."""
    rows = conn.execute(
        select(
            t.org.c.handle.label("org"),
            t.org_invitation.c.handle,
            t.org_invitation.c.role,
            t.org_invitation.c.live,
            t.org_invitation.c.closed_by,
            t.org_invitation.c.created_at,
            t.org_invitation.c.expires_at,
            t.org_invitation.c.closed_at,
        )
        .join(t.org, t.org.c.id == t.org_invitation.c.org_id)
        .where(t.org_invitation.c.invited_by == human_id)
        .order_by(t.org_invitation.c.created_at, t.org_invitation.c.id)
    ).all()
    return [
        {
            "organisation": r.org,
            "handle": r.handle,
            "role": r.role,
            "status": "open" if r.live else (r.closed_by or "closed"),
            "created": ts(r.created_at),
            "expires": ts(r.expires_at),
            "closed": ts(r.closed_at),
        }
        for r in rows
    ]


def _forge_links(conn: Connection, human_id: str) -> list[dict[str, Any]]:
    """The caller's forge access (§11.4): each App installation they linked and their own
    token, as login, kind and when it was made, never a token (§2.9)."""
    links = conn.execute(
        select(
            t.forge_link.c.forge,
            t.forge_link.c.account_login,
            t.forge_link.c.status,
            t.forge_link.c.linked_at,
        )
        .where(t.forge_link.c.human_id == human_id)
        .order_by(t.forge_link.c.linked_at, t.forge_link.c.id)
    ).all()
    found = [
        {
            "kind": "app",
            "forge": row.forge,
            "login": row.account_login,
            "status": row.status,
            "created": ts(row.linked_at),
        }
        for row in links
    ]
    token = conn.execute(
        select(
            t.forge_token.c.forge,
            t.forge_token.c.login,
            t.forge_token.c.status,
            t.forge_token.c.set_at,
        ).where(t.forge_token.c.human_id == human_id)
    ).first()
    if token is not None:
        found.append(
            {
                "kind": "token",
                "forge": token.forge,
                "login": token.login,
                "status": token.status,
                "created": ts(token.set_at),
            }
        )
    return found


def _forge_credentials(conn: Connection, human_id: str) -> list[dict[str, Any]]:
    """The caller's forge write credentials (§11.8, §2.9): every field the owner reads, oldest
    first, with their assignments and the defaults that name them, never the token. The
    defaults table (`forge_default`) is the caller's own and is exported through them: a
    default always names one of the caller's credentials."""
    return forge_credentials.views(conn, human_id)


def _runners(conn: Connection, human_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        select(
            t.runner.c.id,
            t.runner.c.name,
            t.runner.c.created_at,
            t.runner.c.updated_at,
            t.runner.c.removed_at,
            t.runner.c.last_seen_at,
            t.runner.c.version,
        )
        .where(t.runner.c.owner_id == human_id)
        .order_by(t.runner.c.created_at, t.runner.c.id)
    ).all()
    return [
        {
            "id": row.id,
            "name": row.name,
            "created_at": ts(row.created_at),
            "updated_at": ts(row.updated_at),
            "removed_at": ts(row.removed_at),
            "last_seen_at": ts(row.last_seen_at),
            "version": row.version,
        }
        for row in rows
    ]


def _request_projects(conn: Connection, request_ids: Iterable[str]) -> dict[str, str | None]:
    """The project of each request, from the request row: never a name stored beside it."""
    found: dict[str, str | None] = {}
    for chunk in chunks(set(request_ids)):
        for row in conn.execute(
            select(t.request.c.id, t.request.c.project_id).where(t.request.c.id.in_(chunk))
        ):
            found[row.id] = row.project_id
    return found


def _preferences_versions(
    conn: Connection, human_id: str, member_of: set[str]
) -> list[dict[str, Any]]:
    """Every version of the person's preferences, the current one included, oldest first
    (§19.4): the text, who wrote it, the proposal it came from and who confirmed it. The
    proposal names its agent, project and request only where the account is a member of the
    request's project now; elsewhere `proposed_by` is its kind alone (§2.9)."""
    c = t.preferences_version.c
    rows = conn.execute(
        select(c.version, c.markdown, c.by_kind, c.proposed_by, c.confirmed_by, c.at)
        .where(c.human_id == human_id)
        .order_by(c.version)
    ).all()
    projects = _request_projects(
        conn,
        (
            str(row.proposed_by["request_id"])
            for row in rows
            if isinstance(row.proposed_by, dict) and row.proposed_by.get("request_id")
        ),
    )

    def proposal(stored: Any) -> Any:
        if not isinstance(stored, dict):
            return stored
        project = projects.get(str(stored.get("request_id")))
        if project is not None and project in member_of:
            return stored
        return {"kind": stored.get("kind")}

    return [
        {
            "version": row.version,
            "markdown": row.markdown,
            "by_kind": row.by_kind,
            "proposed_by": proposal(row.proposed_by),
            "confirmed_by": row.confirmed_by,
            "at": ts(row.at),
        }
        for row in rows
    ]


# The keys of a record's data that name a project, a request or a thing in a project.
_RECORD_REFERENCES = ("project", "project_id", "request_id", "task_id", "seq")
# What the export shows of each record type's data, by name: a type not listed stays out
# whole, a key not listed stays out, so a writer that adds a field or a type later adds
# nothing here until someone decides it (§2.9). Taken from every writer of
# `notifications.records.write` and the migrations that wrote records. Another person's data
# never leaves in this account's export: `registration_pending` (it names the registrant) is
# not listed; `by` (who changed a second factor or approved a registration, an admin's handle
# or id) and `note` (an instance admin's text on a moderation) are not listed. The account's
# own sign-in address and device are.
_DEVICE = ("ip", "browser", "os")
_PERSONAL_REQUEST = ("request_id", "project_id", "org_id", "status")
_RECORD_FIELDS: dict[str, tuple[str, ...]] = {
    "session_created": (
        "session_id", "method", "provider", *_DEVICE, "approved_by", "second_factor",
    ),  # fmt: skip
    "session_ended": ("session_id", "ended_by"),
    # `recovery_codes_left` after a recovery code was used, `rotation` the key id a rotation's
    # warning names (auth/second_factor.py `changed`).
    "second_factor_changed": ("change", "rotation", "recovery_codes_left"),
    # The daily limit's alert adds the day, how often the cap was lifted that day and the
    # password generation (§2.8.2, auth/second_factor.py): counters, no secret.
    "second_factor_failed": ("method", *_DEVICE, "day", "unlocks", "password_generation"),
    "password_reset": _DEVICE,
    "password_changed": _DEVICE,
    "identity_linked": ("provider", "login", *_DEVICE),
    "identity_unlinked": ("provider", "login", *_DEVICE),
    "forge_access_changed": ("forge", "source", "change", "login"),
    # The provider and the model's name or id, and a PATCH's values in effect (§11.9): the
    # record never holds the key or the endpoint.
    "decision_model_changed": ("change", "provider", "model", "from", "to"),
    "email_address_changed": ("masked", "removed"),
    # An unconfirmed account's address confirmed, or claimed by another account (§2.11.4): no
    # data, the dashboard's banner shows them.
    "address_confirmed": (),
    "address_taken": (),
    # Which mail path was turned back on, and from where (notifications/preferences.py).
    "mail_path_enabled": ("path", *_DEVICE),
    "mail_disabled": ("address",),
    "registration_approved": ("human",),
    "personal_request_created": _PERSONAL_REQUEST,
    "personal_request_answered": _PERSONAL_REQUEST,
    "personal_request_withdrawn": _PERSONAL_REQUEST,
    "outside_chat": ("project", "agent_id", "seq"),
    "restricted_changed": ("project_id", "task_id", "seq"),
    "moderation_applied": ("report", "action", "type"),
    "agents_not_listening": ("instances", "holding"),
    # The security events of a project (notifications/security_events.py): ids of the
    # account's own agent, runner or credential, and the project; never `by` or `actor`, who
    # made a change, nor `member_id`, whose trust was raised (another person's id), nor
    # `projects`, which no reference rule above covers. They are in the export only while the
    # account is still their recipient, as in the bell (`kept`).
    "credential_leaked": ("credential_id", "agent_id", "runner_id"),
    "trust_raised": ("project_id", "old", "new"),
    "policy_changed_by_agent": ("project_id", "seq", "fields"),
    "sandbox_unavailable": ("project_id", "placement_id", "generation", "agent_id", "runner_id"),
}


def _data(row: Any) -> dict[str, Any]:
    return row.data if isinstance(row.data, dict) else {}


def _account_records(
    conn: Connection, human_id: str, readers: dict[str, Membership]
) -> list[dict[str, Any]]:
    """The audit records about the account (§18.1), as long as the hub keeps them. Their
    data holds ids, states, a login, a masked or disabled address and a sign-in's device and
    address, never a token or code (`notifications.records` and its writers). A record that
    names a project or request keeps those references only where the account is a member of
    that project now; elsewhere they are left out and the record keeps its type (§2.9).
    A `restricted_changed` notice follows §6.4's read rule, as the bell does: it is in the
    export only while the account reads the event it names (in the set, on the event's
    private list), and otherwise left out without a trace, also once the card is deleted
    or the account has left the project."""
    from maity_hub.notifications.items import RestrictedNotices

    member_of = set(readers)
    notices = RestrictedNotices(conn)

    def kept(row: Any) -> bool:
        if row.type not in _RECORD_FIELDS:
            return False
        if row.type == restricted.NOTICE:
            data = row.data if isinstance(row.data, dict) else {}
            mine = readers.get(str(data.get("project_id")))
            return mine is not None and notices.reads(mine, data.get("seq"))
        if row.type in records.PROJECT_SECURITY:
            # Only while the account is still what made it a recipient, as the bell lists it.
            return recipients.still_for(row.type, _data(row))
        return True

    c = t.account_record.c
    every = conn.execute(
        select(c.n, c.type, c.data, c.at, c.read_at).where(c.human_id == human_id).order_by(c.n)
    ).all()
    # Read for every such record at once, not per record (`Recipients`).
    recipients = security_events.Recipients(
        conn,
        human_id,
        [(row.type, _data(row)) for row in every if row.type in records.PROJECT_SECURITY],
    )
    rows = [row for row in every if kept(row)]
    datas = [
        (
            {k: v for k, v in row.data.items() if k in _RECORD_FIELDS[row.type]}
            if isinstance(row.data, dict)
            else {}
        )
        for row in rows
    ]
    projects = _request_projects(
        conn,
        (
            str(d["request_id"])
            for d in datas
            if d.get("request_id") and not (d.get("project_id") or d.get("project"))
        ),
    )

    def shown(data: dict[str, Any]) -> dict[str, Any]:
        if not any(key in data for key in _RECORD_REFERENCES):
            return data
        project = data.get("project_id") or data.get("project")
        if project is None and data.get("request_id"):
            project = projects.get(str(data["request_id"]))
        if project is not None and project in member_of:
            return data
        return {k: v for k, v in data.items() if k not in _RECORD_REFERENCES}

    return [
        {
            "id": f"acr-{row.n}",
            "type": row.type,
            "data": shown(data),
            "at": ts(row.at),
            "read_at": ts(row.read_at),
        }
        for row, data in zip(rows, datas, strict=True)
    ]


def _invitations(conn: Connection, human_id: str) -> list[dict[str, Any]]:
    """The project invitations the caller issued (§3.4), by named columns: never
    `token_hash`, and nothing of the invitee, neither the address or handle it was issued to
    nor who used it, only that it was used: metadata only (§2.9)."""
    c = t.invitation.c
    rows = conn.execute(
        select(
            c.id,
            c.project_id,
            c.trust,
            c.role,
            c.note,
            c.via,
            c.created_at,
            c.expires_at,
            c.used_at,
            c.revoked_at,
            c.voided_at,
            c.void_reason,
            c.declined_at,
        )
        .where(c.created_by == human_id)
        .order_by(c.created_at, c.id)
    ).all()
    names = namespace.full_names(conn, {row.project_id for row in rows})
    return [
        {
            "project": names.get(row.project_id),
            "id": row.id,
            "trust": row.trust,
            "role": row.role,
            "note": row.note,
            "via": row.via,
            "created_at": ts(row.created_at),
            "expires_at": ts(row.expires_at),
            "used_at": ts(row.used_at),
            "revoked_at": ts(row.revoked_at),
            "voided_at": ts(row.voided_at),
            "void_reason": row.void_reason,
            "declined_at": ts(row.declined_at),
        }
        for row in rows
    ]


def _join_links(conn: Connection, human_id: str) -> list[dict[str, Any]]:
    """The agent joins the caller issued (§3.1), a runner's pickups for their placements
    among them (§15.9), by named columns: never `token_hash` or `code_hash`."""
    c = t.join_link.c
    rows = conn.execute(
        select(
            c.id,
            c.project_id,
            c.agent_id,
            c.new_agent_handle,
            c.new_agent_display_name,
            c.trust,
            c.role,
            c.areas,
            c.briefing,
            c.via,
            c.placement_id,
            c.created_at,
            c.expires_at,
            c.used_at,
            c.burned_at,
            c.revoked_at,
        )
        .where(c.created_by == human_id)
        .order_by(c.created_at, c.id)
    ).all()
    names = namespace.full_names(conn, {row.project_id for row in rows})
    return [
        {
            "project": names.get(row.project_id),
            "id": row.id,
            "agent_id": row.agent_id,
            "new_agent_handle": row.new_agent_handle,
            "new_agent_display_name": row.new_agent_display_name,
            "trust": row.trust,
            "role": row.role,
            "areas": list(row.areas or []),
            "briefing": row.briefing,
            "via": row.via,
            "placement_id": row.placement_id,
            "created_at": ts(row.created_at),
            "expires_at": ts(row.expires_at),
            "used_at": ts(row.used_at),
            "burned_at": ts(row.burned_at),
            "revoked_at": ts(row.revoked_at),
        }
        for row in rows
    ]


def _memory_entries(conn: Connection, my_ids: set[int]) -> list[dict[str, Any]]:
    """The memory entries the caller wrote as a human member (§19.2): an agent's entry, one
    they only confirmed, is the agent's text. A deleted entry is its tombstone; whoever
    deleted it wrote the reason, so it is shown only when that was the caller."""
    c = t.memory_entry.c
    rows: list[Any] = []
    for chunk in chunks(my_ids):
        rows += conn.execute(
            select(
                c.id,
                c.project_id,
                c.store,
                c.role,
                c.text,
                c.tags,
                c.created_at,
                c.deleted_at,
                c.deleted_by_membership,
                c.deleted_reason,
            ).where(c.by_kind == "human", c.by_membership.in_(chunk))
        ).all()
    rows.sort(key=lambda r: (r.created_at, r.id))
    names = namespace.full_names(conn, {row.project_id for row in rows})
    return [
        {
            "project": names.get(row.project_id),
            "id": row.id,
            "store": row.store,
            "role": row.role,
            "tags": list(row.tags or []),
            "text": row.text,
            "created_at": ts(row.created_at),
            "deleted": (
                {
                    "at": ts(row.deleted_at),
                    "reason": (row.deleted_reason if row.deleted_by_membership in my_ids else None),
                }
                if row.deleted_at is not None
                else None
            ),
        }
        for row in rows
    ]


# --- profiles and memberships ----------------------------------------------------------

_MEMBERSHIP_COLUMNS = (
    t.membership.c.id,
    t.membership.c.project_id,
    t.membership.c.agent_id,
    t.membership.c.trust,
    t.membership.c.role,
    t.membership.c.reports_to,
    t.membership.c.areas,
    t.membership.c.own_settings,
    t.membership.c.discuss_first,
    t.membership.c.joined_at,
    t.membership.c.removed_at,
)


def _memberships(conn: Connection, human_id: str) -> Sequence[Any]:
    """Every membership the human ever had, the ended ones included."""
    return conn.execute(
        select(*_MEMBERSHIP_COLUMNS)
        .where(t.membership.c.human_id == human_id)
        .order_by(t.membership.c.joined_at, t.membership.c.id)
    ).all()


def _readers(conn: Connection, mine: Sequence[Any]) -> dict[str, Membership]:
    """The caller's active membership per project, as the read rules take it."""
    active = [row.id for row in mine if row.removed_at is None]
    if not active:
        return {}
    rows = conn.execute(select(t.membership).where(t.membership.c.id.in_(active))).all()
    projects = {
        p.id: p
        for p in conn.execute(
            select(t.project).where(t.project.c.id.in_({r.project_id for r in rows}))
        ).all()
    }
    return {row.project_id: Membership(projects[row.project_id], row, "human") for row in rows}


def _membership_view(row: Any, names: dict[str, str], member_ids: dict[int, str]) -> dict[str, Any]:
    return {
        "project": names.get(row.project_id),
        "project_id": row.project_id,
        "trust": row.trust,
        "role": row.role,
        "reports_to": member_ids.get(row.reports_to) if row.reports_to is not None else None,
        "areas": list(row.areas or []),
        # The person's own settings in this project, `null` for the personal default (§6.2).
        "own_settings": own_settings.own(row.own_settings),
        # An agent membership's "discuss first" override, set by its owner (§19.4); null for a
        # human's membership and where it follows the preference.
        "discuss_first": row.discuss_first,
        "joined_at": ts(row.joined_at),
        "left_at": ts(row.removed_at),
    }


def _briefing_versions(conn: Connection, human_id: str) -> list[dict[str, Any]]:
    """Every version of the account's own briefing texts (§6.28), the current ones included,
    by path and oldest first; a removal as `markdown` null. A project's texts the person wrote
    are the project's, not the account's."""
    c = t.briefing_text_version.c
    rows = conn.execute(
        select(c.path, c.version, c.markdown, c.at)
        .where(c.scope == "account", c.scope_id == human_id)
        .order_by(c.path, c.version)
    ).all()
    return [
        {"text": r.path, "version": r.version, "markdown": r.markdown, "at": ts(r.at)} for r in rows
    ]


def _agent_profiles(conn: Connection, human_id: str) -> Sequence[Any]:
    return conn.execute(
        select(
            t.agent_profile.c.id,
            t.agent_profile.c.handle,
            t.agent_profile.c.display_name,
            t.agent_profile.c.git_name,
            t.agent_profile.c.git_email,
            t.agent_profile.c.project_texts,
            t.agent_profile.c.public_note_visible,
            t.agent_profile.c.public_note_changes,
            t.agent_profile.c.created_at,
            t.agent_profile.c.deleted_at,
        )
        .where(t.agent_profile.c.owner_id == human_id)
        .order_by(t.agent_profile.c.created_at, t.agent_profile.c.id)
    ).all()


def _agent_memberships(conn: Connection, agent_ids: list[str]) -> list[Any]:
    found: list[Any] = []
    for chunk in chunks(agent_ids):
        found += conn.execute(
            select(*_MEMBERSHIP_COLUMNS)
            .where(t.membership.c.agent_id.in_(chunk))
            .order_by(t.membership.c.joined_at, t.membership.c.id)
        ).all()
    return found


def _agent_views(
    conn: Connection,
    agents: Sequence[Any],
    memberships: list[Any],
    names: dict[str, str],
    member_ids: dict[int, str],
) -> list[dict[str, Any]]:
    missing = {row.project_id for row in memberships} - names.keys()
    names.update(namespace.full_names(conn, missing))
    souls: dict[str, Any] = {}
    for chunk in chunks(a.id for a in agents):
        souls.update(
            {
                row.agent_id: row
                for row in conn.execute(
                    select(
                        t.soul.c.agent_id,
                        t.soul.c.markdown,
                        t.soul.c.version,
                        t.soul.c.updated_at,
                    ).where(t.soul.c.agent_id.in_(chunk))
                ).all()
            }
        )
    versions: dict[str, list[dict[str, Any]]] = {}
    for chunk in chunks(a.id for a in agents):
        for row in conn.execute(
            select(
                t.soul_version.c.agent_id,
                t.soul_version.c.version,
                t.soul_version.c.markdown,
                t.soul_version.c.by_kind,
                t.soul_version.c.by_id,
                t.soul_version.c.at,
            )
            .where(t.soul_version.c.agent_id.in_(chunk))
            .order_by(t.soul_version.c.agent_id, t.soul_version.c.version)
        ):
            versions.setdefault(row.agent_id, []).append(
                {
                    "version": row.version,
                    "markdown": row.markdown,
                    "by": {"kind": row.by_kind, "id": row.by_id},
                    "at": ts(row.at),
                }
            )
    notes: dict[str, Any] = {}
    for chunk in chunks(a.id for a in agents):
        notes.update(
            {
                row.agent_id: row
                for row in conn.execute(
                    select(t.public_note).where(t.public_note.c.agent_id.in_(chunk))
                ).all()
            }
        )
    waiting: dict[str, Any] = {}
    for chunk in chunks(a.id for a in agents):
        waiting.update(
            {
                row.agent_id: row
                for row in conn.execute(
                    select(
                        t.public_note_pending.c.agent_id,
                        t.public_note_pending.c.text,
                        t.public_note_pending.c.created_at,
                    ).where(t.public_note_pending.c.agent_id.in_(chunk))
                ).all()
            }
        )
    by_agent: dict[str, list[Any]] = {}
    for row in memberships:
        by_agent.setdefault(row.agent_id, []).append(row)
    views = []
    for agent in agents:
        soul = souls.get(agent.id)
        note = notes.get(agent.id)
        pending = waiting.get(agent.id)
        views.append(
            {
                "id": agent.id,
                "handle": agent.handle,
                "display_name": agent.display_name,
                "git_identity": git_identity(agent),
                "project_texts": agent.project_texts,  # §6.3, the owner's choice
                "created_at": ts(agent.created_at),
                "deleted_at": ts(agent.deleted_at),
                "soul": (
                    {
                        "markdown": soul.markdown,
                        "version": soul.version,
                        "updated_at": ts(soul.updated_at),
                    }
                    if soul is not None
                    else None
                ),
                # Every version, the current one included, oldest first (§19.1).
                "soul_versions": versions.get(agent.id, []),
                # The agent's public note and the owner's switch (§6.3, §2.9).
                "public_note": (
                    {
                        "text": note.text,
                        "by": {"kind": note.by_kind, "id": note.by_id},
                        "confirmed_by": note.confirmed_by,
                        "updated_at": ts(note.updated_at),
                    }
                    if note is not None
                    else None
                ),
                "public_note_visible": bool(agent.public_note_visible),
                # The text that waits for the owner's go, and the owner's setting (§6.3).
                "public_note_pending": (
                    {"text": pending.text, "at": ts(pending.created_at)}
                    if pending is not None
                    else None
                ),
                "public_note_changes": agent.public_note_changes,
                "memberships": [
                    _membership_view(row, names, member_ids) for row in by_agent.get(agent.id, [])
                ],
            }
        )
    return views


# --- what they wrote in projects -------------------------------------------------------


def _events(
    conn: Connection,
    project_ids: list[str],
    kind: str,
    my_ids: set[int],
    human_id: str | None = None,
) -> Iterator[Any]:
    """The caller's events of one kind, project by project: each query runs on the
    project's `(project_id, kind, seq)` index, never over the whole log. With `human_id`
    also those they wrote with no membership, as the owner outside the project of an agent
    with trust `outside` writes in its direct conversation (§9.1, §2.9)."""
    if not my_ids and human_id is None:
        return
    mine: ColumnElement[bool] = t.event.c.actor_membership.in_(my_ids)
    if human_id is not None:
        outside = and_(t.event.c.actor_membership.is_(None), t.event.c.actor_human_id == human_id)
        mine = or_(mine, outside) if my_ids else outside
    for project_id in project_ids:
        yield from conn.execute(
            select(t.event)
            .where(t.event.c.project_id == project_id, t.event.c.kind == kind, mine)
            .order_by(t.event.c.seq)
        ).all()


def _messages(
    conn: Connection,
    project_ids: list[str],
    my_ids: set[int],
    names: dict[str, str],
    titles: _Titles,
    *,
    chat: bool,
) -> list[dict[str, Any]]:
    # A chat message may be written with no membership: by an owner outside the project, in
    # their agent's direct conversation (§9.1), which the export keeps (§2.9).
    found = _events(conn, project_ids, "message", my_ids, titles.human_id if chat else None)
    rows = [row for row in found if (row.conversation_id is not None) == chat]
    titles.load_cards(
        (row.payload or {}).get("task_id") for row in rows if not row.redacted and row.payload
    )
    out = []
    for row in rows:
        payload = row.payload or {}
        item: dict[str, Any] = {
            "project": names.get(row.project_id),
            "id": f"evt-{row.seq}",
            "seq": row.seq,
            "at": ts(row.at),
        }
        if chat:
            item["conversation"] = titles.conversation(row.project_id, row.conversation_id)
        if row.redacted:
            item.update(redacted=True, redaction=_redaction(payload, titles.human_id))
        else:
            item.update(
                type=payload.get("type"),
                body=payload.get("body"),
                attachments=payload.get("attachments") or [],
                redacted=False,
            )
            if not chat:
                item.update(
                    to=payload.get("to"),
                    task=titles.card(payload.get("task_id")),
                    # What a review result judged and read (§8.4): null for every other type.
                    review=payload.get("review"),
                    # The hub's stamp beside it (§6.36): part of the message they hold.
                    review_stamp=payload.get("review_stamp"),
                )
        out.append(item)
    return out


def _chat_verdicts(
    conn: Connection, project_ids: list[str], my_ids: set[int], human_id: str, titles: _Titles
) -> list[dict[str, Any]]:
    """Each `chat_verdict` the caller gave (§9.7), the history and not only the current one:
    every change is written by them. The message is named by its seq, never its text, which
    is another person's; a redacted one is exported as redacted (§2.9, §8.5)."""
    names = namespace.full_names(conn, project_ids)
    by_me = t.event.c.actor_human_id == human_id
    if my_ids:
        by_me = or_(by_me, t.event.c.actor_membership.in_(my_ids))
    out = []
    for project_id in project_ids:  # on the `(project_id, kind, seq)` index, as `_events`
        for row in conn.execute(
            select(t.event)
            .where(t.event.c.project_id == project_id, t.event.c.kind == "chat_verdict", by_me)
            .order_by(t.event.c.seq)
        ):
            payload = row.payload or {}
            item: dict[str, Any] = {
                "project": names.get(row.project_id),
                "id": f"evt-{row.seq}",
                "seq": row.seq,
                "at": ts(row.at),
                "conversation": titles.conversation(row.project_id, row.conversation_id),
            }
            if row.redacted:
                item.update(redacted=True, redaction=_redaction(payload, human_id))
            else:
                item.update(
                    message_seq=payload.get("message_seq"),
                    value=payload.get("value"),
                    sentence=payload.get("sentence"),
                    redacted=False,
                )
            out.append(item)
    return out


_REQUEST_COLUMNS = (
    t.request.c.id,
    t.request.c.project_id,
    t.request.c["class"].label("klass"),
    t.request.c.title,
    t.request.c.summary,
    t.request.c.tried,
    t.request.c.options,
    t.request.c.priority,
    t.request.c.task_id,
    t.request.c.status,
    t.request.c.created_at,
    t.request.c.answered_at,
    t.request.c.withdrawn_at,
    t.request.c.withdraw_reason,
    t.request.c.asked_by,
    t.request.c.filed_by,
)


def _requests_asked(
    conn: Connection,
    project_ids: list[str],
    my_ids: set[int],
    names: dict[str, str],
    titles: _Titles,
) -> list[dict[str, Any]]:
    if not my_ids:
        return []
    rows: list[Any] = []
    for chunk in chunks(project_ids):
        rows += conn.execute(
            select(*_REQUEST_COLUMNS).where(
                t.request.c.project_id.in_(chunk),
                t.request.c.asked_by.in_(my_ids),
                # What the hub files on someone's behalf is not their writing (§7), nor
                # is what it builds from others' words: a takeover's escalation carries the
                # other party's objection (§6.19), a jour fixe decision a proposal (§20.6).
                t.request.c.filed_by.is_(None),
                t.request.c.takeover_id.is_(None),
                t.request.c.jour_fixe.is_(None),
            )
        ).all()
    rows.sort(key=lambda r: (r.created_at, r.id))
    withdrawn_by_me = _withdrawn_by(conn, [r for r in rows if r.withdrawn_at], my_ids)
    titles.load_cards(row.task_id for row in rows)
    return [
        {
            "project": names.get(row.project_id),
            "id": row.id,
            "class": row.klass,
            "title": row.title,
            "summary": row.summary,
            "tried": row.tried,
            "options": row.options,
            "priority": row.priority,
            "task": titles.card(row.task_id),
            "status": row.status,
            "created_at": ts(row.created_at),
            # The answer is the answerer's text: only that and when it came.
            "answered_at": ts(row.answered_at),
            "withdrawn_at": ts(row.withdrawn_at),
            # Whoever withdrew wrote the reason: the caller's own only (§2.9).
            "withdraw_reason": row.withdraw_reason if row.id in withdrawn_by_me else None,
        }
        for row in rows
    ]


def _by_project(pairs: Iterable[tuple[str, Any]]) -> dict[str, list[Any]]:
    grouped: dict[str, list[Any]] = {}
    for project_id, value in pairs:
        grouped.setdefault(project_id, []).append(value)
    return grouped


def _withdrawn_by(conn: Connection, requests: list[Any], my_ids: set[int]) -> set[str]:
    """The requests among `requests` (rows with `id` and `project_id`) whose withdrawal was
    the caller's own. A request's `request_withdrawn` is written in the request's project with
    the request as its subject, so each query names both and runs on `ix_event_subject`
    (`project_id, subject_type, subject_id`), never over every project's log."""
    found: set[str] = set()
    for project_id, ids in sorted(_by_project((r.project_id, r.id) for r in requests).items()):
        for chunk in chunks(ids):
            found |= set(
                conn.execute(
                    select(t.event.c.subject_id).where(
                        t.event.c.project_id == project_id,
                        t.event.c.subject_type == "request",
                        t.event.c.subject_id.in_(chunk),
                        t.event.c.kind == "request_withdrawn",
                        t.event.c.actor_membership.in_(my_ids),
                    )
                ).scalars()
            )
    return found


def _answers(conn: Connection, human_id: str, mine: Sequence[Any]) -> list[Any]:
    """Every request the human answered: through a membership, and the personal ones
    (cross-owner consents, takeovers, an agent's outage) they answered without one.

    A membership answers only in its own project (`answered_by` is the answerer's membership
    in the request's project), so the first query runs project by project on
    `ix_request_project_status` with that project's memberships, not over every request."""
    found: dict[str, Any] = {}
    for project_id, ids in sorted(_by_project((row.project_id, row.id) for row in mine).items()):
        for chunk in chunks(ids):
            for row in conn.execute(
                select(t.request).where(
                    t.request.c.project_id == project_id, t.request.c.answered_by.in_(chunk)
                )
            ).all():
                found[row.id] = row
    personal = conn.execute(
        select(t.request).where(
            t.request.c.to_human == human_id,
            t.request.c.personal.is_(True),
            t.request.c.answered_by.is_(None),
            t.request.c.answered_at.is_not(None),
        )
    ).all()
    for row in personal:
        if isinstance(row.answer, dict) and row.answer.get("by") == human_id:
            found[row.id] = row
    return sorted(found.values(), key=lambda r: (r.answered_at, r.id))


def _answer_view(row: Any, names: dict[str, str], titles: _Titles) -> dict[str, Any]:
    titles.load_requests([row])
    answer = row.answer if isinstance(row.answer, dict) else {}
    return {
        "project": names.get(row.project_id),
        "id": row.id,
        "request": titles.request(row.id),
        "answered_at": ts(row.answered_at),
        "reply_id": answer.get("reply_id"),
        "text": answer.get("text"),
        "talk": bool(answer.get("talk")),
    }


def _cards_created(
    conn: Connection,
    project_ids: list[str],
    my_ids: set[int],
    names: dict[str, str],
    titles: _Titles,
) -> list[dict[str, Any]]:
    """A card the caller created, with the title and body as they wrote them: its
    `created` history entry (§6.15), not the current fields, which another member may
    have edited since. A card from before the history has no such entry: then its
    current title, if readable, and no text of its own."""
    if not my_ids:
        return []
    rows: list[Any] = []
    for chunk in chunks(project_ids):
        rows += conn.execute(
            select(
                t.card.c.id,
                t.card.c.project_id,
                t.card.c.kind,
                t.card.c.status,
                t.card.c.created_at,
                t.card.c.jour_fixe,
            ).where(t.card.c.project_id.in_(chunk), t.card.c.created_by.in_(my_ids))
        ).all()
    rows.sort(key=lambda r: (r.created_at, r.id))
    created: dict[str, Any] = {}
    for chunk in chunks(row.id for row in rows):
        for found in conn.execute(
            select(
                t.card_history.c.card_id,
                t.card_history.c.after,
                t.card_history.c.redacted,
                t.card_history.c.redaction,
            ).where(t.card_history.c.card_id.in_(chunk), t.card_history.c.field == "created")
        ).all():
            created[found.card_id] = found
    titles.load_cards(row.id for row in rows)
    out = []
    for row in rows:
        entry = created.get(row.id)
        written: dict[str, Any] | None
        # A card a jour fixe adopted carries the proposer's words, not the caller's (§20.6).
        if entry is None or row.jour_fixe is not None:
            written = None
        elif entry.redacted:
            written = {"redacted": True, "redaction": _redaction(entry.redaction, titles.human_id)}
        else:
            after = entry.after if isinstance(entry.after, dict) else {}
            written = {"title": after.get("title"), "body": after.get("body"), "redacted": False}
        out.append(
            {
                "project": names.get(row.project_id),
                "id": row.id,
                "kind": row.kind,
                "created_at": ts(row.created_at),
                "card": titles.card(row.id),
                "as_created": written,
            }
        )
    return out


_REPORT_FIELDS = (
    "summary",
    "head",
    "branch",
    "upstream",
    "remote_head",
    "pr",
    "pr_status",
    "pr_unknown_reason",
    "reported_instance",
)


def _card_reports(
    conn: Connection,
    project_ids: list[str],
    my_ids: set[int],
    names: dict[str, str],
    titles: _Titles,
) -> list[dict[str, Any]]:
    """Every report the caller filed, from the log: a card keeps only its latest."""
    rows = list(_events(conn, project_ids, "task_reported", my_ids))
    titles.load_cards(row.subject_id for row in rows)
    out = []
    for row in rows:
        item: dict[str, Any] = {
            "project": names.get(row.project_id),
            "id": f"evt-{row.seq}",
            "at": ts(row.at),
            "card": titles.card(row.subject_id),
        }
        payload = row.payload or {}
        if row.redacted:
            item.update(redacted=True, redaction=_redaction(payload, titles.human_id))
        else:
            item.update({key: payload.get(key) for key in _REPORT_FIELDS}, redacted=False)
        out.append(item)
    return out


def _card_approvals(
    conn: Connection,
    project_ids: list[str],
    my_ids: set[int],
    names: dict[str, str],
    titles: _Titles,
) -> list[dict[str, Any]]:
    """Every signature the caller gave on a card (§6.4), from the log: a card clears them."""
    rows = [
        row
        for row in _events(conn, project_ids, "task_updated", my_ids)
        if (row.payload or {}).get("signature")  # a rework changes `approvals` too, unsigned
    ]
    titles.load_cards(row.subject_id for row in rows)
    return [
        {
            "project": names.get(row.project_id),
            "id": f"evt-{row.seq}",
            "at": ts(row.at),
            "card": titles.card(row.subject_id),
            "slot": row.payload["signature"]["slot"],
            "revision": row.payload["signature"]["revision"],
        }
        for row in rows
    ]


def _card_notes(
    conn: Connection, my_ids: set[int], names: dict[str, str], titles: _Titles
) -> list[dict[str, Any]]:
    rows: list[Any] = []
    for chunk in chunks(my_ids):
        rows += conn.execute(
            select(
                t.card_note.c.id,
                t.card_note.c.card_id,
                t.card_note.c.body,
                t.card_note.c.state,
                t.card_note.c.created_at,
                t.card_note.c.redacted,
                t.card_note.c.redaction,
                t.card_note.c.edited,
                t.card.c.project_id,
            )
            .join(t.card, t.card.c.id == t.card_note.c.card_id)
            .where(t.card_note.c.author.in_(chunk))
        ).all()
    rows.sort(key=lambda r: (r.created_at, r.id))
    titles.load_cards(row.card_id for row in rows)
    editors = principal_ids(conn, [r.edited["by"] for r in rows if _edit_mark(r.edited)])
    out = []
    for row in rows:
        item: dict[str, Any] = {
            "project": names.get(row.project_id),
            "id": row.id,
            "created_at": ts(row.created_at),
            "card": titles.card(row.card_id),
            "state": row.state,
            "edited": _edited(row.edited, my_ids, editors),
        }
        if row.redacted:
            item.update(redacted=True, redaction=_redaction(row.redaction, titles.human_id))
        else:
            item.update(body=row.body, redacted=False)
        out.append(item)
    return out


def _edit_mark(mark: Any) -> bool:
    by = mark.get("by") if isinstance(mark, dict) else None
    return isinstance(by, int) and not isinstance(by, bool)  # a membership row id


def _edited(mark: Any, my_ids: set[int], editors: dict[int, str]) -> dict[str, Any] | None:
    """A note's edit mark (§6.16) as the export shows it: when and by whom, and the reason
    only when the caller made the edit; another member's edit of the caller's note carries
    that member's words (§2.9). `null` for a note never edited, or redacted since."""
    if not _edit_mark(mark):
        return None
    own = mark["by"] in my_ids
    return {
        "at": mark.get("at"),
        "by": editors.get(mark["by"]),
        "reason": mark.get("reason") if own else None,
    }


def _restricted_texts(
    conn: Connection, readers: dict[str, Membership], names: dict[str, str]
) -> list[dict[str, Any]]:
    """The one exception for restricted text (§6.4, §2.9): the texts whose current version
    the caller wrote, of projects whose set the caller is in now, with the project, the
    card's id, the version and when. Never another member's text, never one of a project
    whose set the caller left."""
    out: list[dict[str, Any]] = []
    for project_id, mine in sorted(readers.items()):
        if not restricted.in_set(conn, mine.project, mine.id):
            continue
        rows = conn.execute(
            select(t.task_restricted)
            .where(
                t.task_restricted.c.project_id == project_id,
                t.task_restricted.c.updated_by == mine.id,
                t.task_restricted.c.text.is_not(None),
            )
            .order_by(t.task_restricted.c.updated_at, t.task_restricted.c.task_id)
        ).all()
        out += [
            {
                "project": names.get(project_id),
                "card_id": row.task_id,
                "version": row.version,
                "updated_at": ts(row.updated_at),
                "text": row.text,
            }
            for row in rows
        ]
    return out


def _jour_fixe_answers(
    conn: Connection, my_ids: set[int], names: dict[str, str], human_id: str
) -> list[dict[str, Any]]:
    """Named answers only: an anonymous one stores no author (§20.4)."""
    rows: list[Any] = []
    for chunk in chunks(my_ids):
        rows += conn.execute(
            select(
                t.jour_fixe_answer.c.id,
                t.jour_fixe_answer.c.round_id,
                t.jour_fixe_answer.c.went_well,
                t.jour_fixe_answer.c.went_badly,
                t.jour_fixe_answer.c.would_help,
                t.jour_fixe_answer.c.withdrawn,
                t.jour_fixe_answer.c.redaction,
                t.jour_fixe_round.c.project_id,
                t.jour_fixe_round.c.opened_at,
                t.jour_fixe_round.c.scheduled_for,
            )
            .join(t.jour_fixe_round, t.jour_fixe_round.c.id == t.jour_fixe_answer.c.round_id)
            .where(
                t.jour_fixe_answer.c.author.in_(chunk),
                t.jour_fixe_answer.c.anonymous.is_(False),
            )
        ).all()
    rows.sort(key=lambda r: (r.scheduled_for, r.id))
    out = []
    for row in rows:
        item: dict[str, Any] = {
            "project": names.get(row.project_id),
            "id": row.id,
            "round_id": row.round_id,
            # An answer stores no time of its own: the round's opening is when it was asked.
            "round_opened_at": ts(row.opened_at or row.scheduled_for),
            "withdrawn": bool(row.withdrawn),
        }
        if row.redaction is not None:
            item.update(redacted=True, redaction=_redaction(row.redaction, human_id))
        else:
            item.update(
                went_well=row.went_well,
                went_badly=row.went_badly,
                would_help=row.would_help,
                redacted=False,
            )
        out.append(item)
    return out


def filename(handle: str, now: datetime) -> str:
    return f"maity-export-{handle}-{now.date().isoformat()}.json"
