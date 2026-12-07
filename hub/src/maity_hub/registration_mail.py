"""The mail registration sends (docs/api.md §2.7.1): the link to confirm an address, and
the note to an address that has an account already.

Both go through the mail outbox in the caller's transaction, so they leave only if it
commits, and on the registration budget (§16.2): over it nothing is sent, as for
sign-in mail. A reply to a request: plain text in the language the request's
`Accept-Language` names, the headers of §18.5 and no unsubscribe part. The link names
no handle, no project and no other link; the hub keeps of it only the hash of its nonce
with the pending registration.
"""

from __future__ import annotations

import re
import secrets
from typing import Any

from sqlalchemy import Connection, select, update

from maity_hub import catalog, clock, languages, visitor_language
from maity_hub import tables as t
from maity_hub.auth import sessions
from maity_hub.codes import digest
from maity_hub.mail import outbox
from maity_hub.notifications import tokens

KINDS = ("register_link", "already_registered")

_LANGUAGE = re.compile(r"^\s*([A-Za-z]{2,3})((?:-[A-Za-z0-9-]+)?)\s*(?:;|,|$)")


def language_of(accept_language: str | None, words: str = "registration_mail") -> str:
    """The first language of an `Accept-Language` (of the parts the hub reads,
    `visitor_language.accept_parts`, a tag at most `visitor_language.TAG_MAX` long), or a stored
    tag, that has these words, else English (§2.7.1). `zh-CN` reads `zh-Hans`, as on the public
    pages; a language without these words yet is passed over."""
    offered = [tag for tag in languages.INTERFACE if catalog.speaks(words, tag)]
    for part in visitor_language.accept_parts(accept_language):
        found = _LANGUAGE.match(part)
        if found and len(found.group(1) + found.group(2)) <= visitor_language.TAG_MAX:
            match = visitor_language.offered_match(
                (found.group(1) + found.group(2)).lower(), offered
            )
            if match:
                return match
    return "en"


def send(
    conn: Connection,
    *,
    kind: str,
    to: str,
    pending_id: str | None = None,
    language: str | None = None,
    hub: Any = None,
) -> None:
    """Send one registration mail in the caller's transaction (it goes out only if that
    commits). `language` is the request's `Accept-Language`, for the note to an address with
    an account (a confirmation link takes it from its pending registration). Without the
    hub's settings, or without a signing key, nothing is sent."""
    if kind not in KINDS:
        raise ValueError(f"unknown registration mail {kind}")
    if hub is None or hub.mail.signing_key is None:
        return
    if kind == "already_registered":
        words = catalog.section("registration_mail", language_of(language))
        body = words["known"].format(url=hub.public_url, login=f"{hub.public_url}/login")
        subject = words["known_subject"]
    else:
        subject, body = _confirm(conn, hub, pending_id)
    outbox.enqueue(conn, kind="registration", to=to, subject=subject, body=body)


def _confirm(conn: Connection, hub: Any, pending_id: str | None) -> tuple[str, str]:
    pending = conn.execute(
        select(t.pending_registration).where(t.pending_registration.c.id == pending_id)
    ).one()
    nonce = secrets.token_urlsafe(16)
    conn.execute(
        update(t.pending_registration)
        .where(t.pending_registration.c.id == pending.id)
        .values(nonce_hash=digest(nonce))
    )
    token = tokens.make(
        hub.mail.signing_key,
        {"i": pending.id, "p": "register", "n": nonce, "x": int(pending.expires_at.timestamp())},
    )
    words = catalog.section(
        "registration_mail", language_of(pending.interface_language or pending.language)
    )
    browser, system = sessions.describe(pending.user_agent)
    body = words["confirm"].format(
        url=hub.public_url,
        link=f"{hub.public_url}/mail/register/{token}",
        time=clock.rfc3339(pending.created_at),
        browser=browser or "?",
        os=system or "?",
        ip=pending.source_ip,
    )
    return words["confirm_subject"], body
