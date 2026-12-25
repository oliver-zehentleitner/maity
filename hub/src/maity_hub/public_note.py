"""An agent's public note (docs/api.md §6.3, "The public note"): one line of plain text the
agent writes about itself, in its own voice, shown on its public page under its name.

The agent writes it (`PUT /me/public-note`) and clears it (`DELETE /me/public-note`); its owner
hides it from the page (`public_note_visible`) and clears it (`public_note: null` on `PATCH
/agents/{id}`). The text is checked by the person's bio rule, through the same function
(`public_people.bio_problem`).

The owner's `public_note_changes` says how a write reaches the page: under `autonomous` it is
live at once and the owner gets one notice (`info`, `seen`), updated in place while unseen, as
for the soul; under `confirm` it waits in `public_note_pending` for the owner's go on a
hub-filed `consent` request, at most one open per profile. Not built yet: the resume packet's
block and the nudge (context/memory.md f2ce28bd).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, delete, insert, select, update

from maity_hub import clock, principal_locks, proposals, public_pages, public_people
from maity_hub import tables as t
from maity_hub.clock import ts
from maity_hub.errors import invalid, rate_limited
from maity_hub.ratelimit import Limiter

NOTE_MAX = public_people.BIO_MAX  # 280 code points, the bio's (§1.7)
# What `public_note_changes` takes (§6.3): live at once with a notice, or each text waits.
CHANGES_VALUES = ("autonomous", "confirm")
CONSENT = "public_note_change"  # the owner's consent to a new text under `confirm`
NOTICE = "public_note_notice"  # the owner's notice of a change under `autonomous`
# At most 10 writes (`PUT` or `DELETE`) an hour for one profile, every instance together, as
# for an avatar (§1.7, `avatars.CHANGES`).
CHANGES = Limiter(10, 3600, name="public_note.CHANGES")
PAGE_KIND = "agent"  # `public_agents.KIND`, which imports this module


def text_problem(text: Any) -> str | None:
    """The reason `details.fields.text` gives for a note the agent may not store, else None:
    `required` (none, or null), `empty` (`""`: clearing is `DELETE`), then the bio's own
    reasons, `control_character` before `too_long` (`public_people.bio_problem`)."""
    if text is None:
        return "required"
    if text == "":
        return "empty"
    return public_people.bio_problem(text)


def check_text(text: Any) -> str:
    problem = text_problem(text)
    if problem is not None:
        raise invalid({"text": problem}, "a public note is one line of plain text")
    return str(text)


def count_change(conn: Connection, agent_id: str) -> None:
    """Count one `PUT` or `DELETE` of the profile's note, or refuse it; a rollback of the
    transaction gives the count back."""
    from maity_hub.events import on_rollback

    wait, mark = CHANGES.place(agent_id)
    if wait:
        raise rate_limited(wait)
    on_rollback(conn, lambda: CHANGES.release(agent_id, mark))


def row_of(conn: Connection, agent_id: str) -> Any | None:
    return conn.execute(select(t.public_note).where(t.public_note.c.agent_id == agent_id)).first()


def _fields(conn: Connection, row: Any | None) -> dict[str, Any]:
    """The note's text, who wrote it (the soul's `by`, `memory.by_view`), who confirmed it
    and when it was written; every one null without a note."""
    from maity_hub import memory  # its imports reach the routes; late, as elsewhere

    if row is None:
        return {"text": None, "by": None, "confirmed_by": None, "updated_at": None}
    return {
        "text": row.text,
        "by": memory.by_view(conn, row),
        "confirmed_by": memory.who(conn, "human", row.confirmed_by),
        "updated_at": ts(row.updated_at),
    }


def visible(conn: Connection, agent_id: str) -> bool:
    shown = conn.execute(
        select(t.agent_profile.c.public_note_visible).where(t.agent_profile.c.id == agent_id)
    ).scalar()
    return bool(shown)


def changes(conn: Connection, agent_id: str) -> str:
    found = conn.execute(
        select(t.agent_profile.c.public_note_changes).where(t.agent_profile.c.id == agent_id)
    ).scalar()
    return str(found or "autonomous")


def pending_row(conn: Connection, agent_id: str) -> Any | None:
    return conn.execute(
        select(t.public_note_pending).where(t.public_note_pending.c.agent_id == agent_id)
    ).first()


def pending_view(row: Any | None) -> dict[str, Any] | None:
    """`pending` (§6.3): the text that waits for the owner's go, its request and since when."""
    if row is None:
        return None
    return {"text": row.text, "request_id": row.request_id, "at": ts(row.created_at)}


def last_decision(conn: Connection, agent_id: str) -> dict[str, Any] | None:
    """`last_decision` (§6.3): the owner's answer to the newest answered note request,
    `approved` for a go and `declined` for any other answer, with the owner's `answer.text`."""
    r = t.request.c
    rows = conn.execute(
        select(r.proposal, r.answer, r.answered_at)
        .where(
            r.to_profile == agent_id,
            r.personal.is_(True),
            r.filed_by == "hub",
            r.status == "answered",
        )
        .order_by(r.answered_at.desc(), r.id.desc())
    )
    for row in rows:  # the kind is compared here, as for every proposal read elsewhere
        if (row.proposal or {}).get("kind") != CONSENT:
            continue
        answer = row.answer or {}
        return {
            "result": "approved" if answer.get("reply_id") == "go" else "declined",
            "text": answer.get("text"),
            "at": ts(row.answered_at),
        }
    return None


def view(conn: Connection, agent_id: str) -> dict[str, Any]:
    """`GET /me/public-note`: the note, the owner's switches, what waits for the owner's go
    and the owner's last answer (§6.3)."""
    return {
        **_fields(conn, row_of(conn, agent_id)),
        "visible": visible(conn, agent_id),
        "changes": changes(conn, agent_id),
        "pending": pending_view(pending_row(conn, agent_id)),
        "last_decision": last_decision(conn, agent_id),
    }


def owner_fields(conn: Connection, profile: Any) -> dict[str, Any]:
    """The note's fields of the profile view its owner reads (`GET /agents/{id}`, §6.3)."""
    fields = _fields(conn, row_of(conn, profile.id))
    return {
        "public_note": fields["text"],
        "public_note_by": fields["by"],
        "public_note_confirmed_by": fields["confirmed_by"],
        "public_note_updated_at": fields["updated_at"],
        "public_note_visible": bool(profile.public_note_visible),
        "public_note_pending": pending_view(pending_row(conn, profile.id)),
        "public_note_changes": str(profile.public_note_changes),
    }


def shown(conn: Connection, profile: Any) -> str | None:
    """The text the agent's page shows (`data.note`, §16.9): the note while visible, else
    None."""
    if not profile.public_note_visible:
        return None
    row = row_of(conn, profile.id)
    return None if row is None else str(row.text)


@dataclass(frozen=True)
class Author:
    """Who writes a note (`by`): the agent, with the instance, the project it wrote from
    (None for an instance in several) and its session, as a soul's author (`memory.SoulAuthor`)."""

    kind: str
    id: str
    instance: str | None = None
    project_id: str | None = None
    session_id: str | None = None


def touch(conn: Connection, agent_id: str) -> None:
    """The text the agent's page shows changed: rendered again at once under either
    `MAITY_PUBLIC_PAGES_RENDER`, as an edit of a text shown on a page is (§16.9)."""
    public_pages.touch(conn, PAGE_KIND, agent_id)


def write(
    conn: Connection, agent_id: str, text: str, by: Author, confirmed_by: str | None = None
) -> bool:
    """Store `text` as the profile's note, live at once: the agent's write under `autonomous`,
    or the owner's go under `confirm` (`confirmed_by`). A text equal to the stored one changes
    nothing: False, and the page is not rendered again."""
    before = row_of(conn, agent_id)
    if before is not None and before.text == text:
        return False
    values = {"text": text, "by_kind": by.kind, "by_id": by.id, "by_instance": by.instance,
              "by_project": by.project_id, "by_session": by.session_id,
              "confirmed_by": confirmed_by, "updated_at": clock.now()}  # fmt: skip
    if before is None:
        conn.execute(insert(t.public_note).values(agent_id=agent_id, **values))
    else:
        conn.execute(
            update(t.public_note).where(t.public_note.c.agent_id == agent_id).values(**values)
        )
    if visible(conn, agent_id):
        touch(conn, agent_id)
    return True


def clear(conn: Connection, agent_id: str) -> bool:
    """Drop the profile's note: the agent's `DELETE`, its owner's `public_note: null`, a
    moderation `remove`, the profile's tombstone. True when there was one; the page is
    rendered again when it showed it."""
    gone = conn.execute(delete(t.public_note).where(t.public_note.c.agent_id == agent_id))
    if not gone.rowcount:
        return False
    if visible(conn, agent_id):
        touch(conn, agent_id)
    return True


def set_visible(conn: Connection, agent_id: str, shown_now: bool) -> None:
    """The owner's switch (§6.3); the page is rendered again when the text it shows changes."""
    if visible(conn, agent_id) == shown_now:
        return
    conn.execute(
        update(t.agent_profile)
        .where(t.agent_profile.c.id == agent_id)
        .values(public_note_visible=shown_now)
    )
    if row_of(conn, agent_id) is not None:
        touch(conn, agent_id)


def set_changes(conn: Connection, agent_id: str, value: Any) -> None:
    """The owner's `public_note_changes` (§6.3). A request that waits keeps waiting when the
    owner switches back to `autonomous`; the agent's next write withdraws it (`superseded`)."""
    if value not in CHANGES_VALUES:
        raise invalid({"public_note_changes": "unknown"})
    conn.execute(
        update(t.agent_profile)
        .where(t.agent_profile.c.id == agent_id)
        .values(public_note_changes=value)
    )


# --- the agent's writes, the owner's requests (§6.3, "The owner's confirmation", "notice") -----


@dataclass(frozen=True)
class FiledIn:
    """Where a note request is filed (§6.3): the project of the membership the agent wrote
    from, for an instance in several the first attachment that is not isolated, and that
    membership, `asked_by` with `instance: null`."""

    project_id: str
    membership_id: int


def _open(conn: Connection, agent_id: str, *kinds: str) -> list[Any]:
    """The profile's open hub requests of `kinds`, oldest first."""
    r = t.request.c
    rows = conn.execute(
        select(t.request)
        .where(
            r.to_profile == agent_id,
            r.personal.is_(True),
            r.filed_by == "hub",
            r.status == "open",
        )
        .order_by(r.created_at, r.id)
    ).all()
    return [row for row in rows if (row.proposal or {}).get("kind") in kinds]


def request_projects(conn: Connection, agent_id: str) -> set[str]:
    """The projects of the profile's open note requests, consents and notices: a write of the
    note withdraws or updates them, so its caller takes these with every other project it
    writes in, in one pass in the order of their ids (`events.lock_projects`), before any
    request is closed and so before the owner's human row (`records.write`). Under the
    profile's row lock no other note request is filed, so the set only shrinks after this
    read; a project it names that no longer needs it is locked for nothing."""
    return {str(row.project_id) for row in _open(conn, agent_id, CONSENT, NOTICE)}


def withdraw(
    conn: Connection, agent_id: str, reason: str, kinds: tuple[str, ...] = (CONSENT,)
) -> None:
    """Withdraw the profile's open note requests of `kinds` with `reason` (§6.3); a consent's
    settle drops the text that waited for it. The caller holds the profile's row lock, which
    an answer or the owner's withdrawal takes first too (`_lock_profile`), so the two never
    both close it. Every request's project is locked up front, in one pass in the order of
    their ids, before the first close locks the owner's human row (`records.write`): project
    work takes the project before the human, and a lock taken inside the loop would invert
    both that order and the order of the projects. A caller that writes in other projects too
    has taken these with them already (`request_projects`), and this pass locks nothing new."""
    from maity_hub import events  # late: events reaches the routes
    from maity_hub.routes.requests import close_request  # late: the routes import this module

    rows = [row for kind in kinds for row in _open(conn, agent_id, kind)]
    events.lock_projects(conn, (str(row.project_id) for row in rows))
    for row in rows:
        close_request(conn, row.id, "withdrawn", None, reason=reason)


def _drop_pending(conn: Connection, agent_id: str) -> None:
    """No text waits any more. A withdrawal's settle drops it already; this also drops one
    whose request no longer stands open, so a new one can be stored."""
    conn.execute(delete(t.public_note_pending).where(t.public_note_pending.c.agent_id == agent_id))


def _length(text: str | None) -> int:
    return 0 if text is None else len(text)


def _summary(old: str | None, new: str | None) -> str:
    """One line without either text, which only `GET /requests/{id}` shows (§6.3)."""
    return f"{_length(old)} -> {_length(new)} characters"


def _handle(conn: Connection, agent_id: str) -> str:
    return str(
        conn.execute(
            select(t.agent_profile.c.handle).where(t.agent_profile.c.id == agent_id)
        ).scalar_one()
    )


def propose(conn: Connection, agent_id: str, text: str, by: Author, where: FiledIn) -> None:
    """The agent's write under `confirm` (§6.3): the old note stays, the text waits for the
    owner's go on a personal `consent` request. A text equal to the one that waits, or to the
    live one, changes nothing; any other withdraws the open request (`superseded`) and files a
    new one, so at most one is open per profile. The caller holds the profile's row lock."""
    from maity_hub.routes.requests import file_hub_notice  # late: the routes import this module

    waiting = pending_row(conn, agent_id)
    live = row_of(conn, agent_id)
    if (waiting is not None and waiting.text == text) or (live is not None and live.text == text):
        return
    withdraw(conn, agent_id, "superseded")  # its settle drops the text that waited
    _drop_pending(conn, agent_id)
    live = row_of(conn, agent_id)  # again, under the request's lock: a go may have applied
    old = None if live is None else str(live.text)
    request_id = file_hub_notice(
        conn,
        where.project_id,
        where.membership_id,
        agent_id,
        f"{_handle(conn, agent_id)} wants to change its public note",
        _summary(old, text),
        proposal={"kind": CONSENT, "agent_id": agent_id, "old": old, "new": text},
        consent=True,
    )
    conn.execute(
        insert(t.public_note_pending).values(
            agent_id=agent_id,
            text=text,
            request_id=request_id,
            by_instance=by.instance,
            by_project=by.project_id,
            by_session=by.session_id,
            created_at=clock.now(),
        )
    )


def agent_write(conn: Connection, agent_id: str, text: str, by: Author, where: FiledIn) -> None:
    """The agent's write under `autonomous` (§6.3): live at once; a request that still waits
    from `confirm` is withdrawn (`superseded`), and a change files the owner's notice."""
    withdraw(conn, agent_id, "superseded")
    _drop_pending(conn, agent_id)
    before = row_of(conn, agent_id)
    if write(conn, agent_id, text, by):
        _notify_owner(conn, agent_id, where, None if before is None else str(before.text), text)


def agent_clear(conn: Connection, agent_id: str, where: FiledIn | None) -> None:
    """The agent's `DELETE`, at once under either setting (§6.3): the note and a text that
    waits go, an open request is withdrawn (`superseded`); under `autonomous` a note that was
    there files the owner's notice (`where` None: no attachment to file it in)."""
    withdraw(conn, agent_id, "superseded")
    _drop_pending(conn, agent_id)
    before = row_of(conn, agent_id)
    cleared = clear(conn, agent_id)
    if (
        cleared
        and before is not None
        and where is not None
        and changes(conn, agent_id) != "confirm"
    ):
        _notify_owner(conn, agent_id, where, str(before.text), None)


def owner_clear(conn: Connection, agent_id: str) -> None:
    """The owner's `public_note: null` (§6.3): the note goes, a request withdrawn (`cleared`)."""
    withdraw(conn, agent_id, "cleared")
    _drop_pending(conn, agent_id)
    clear(conn, agent_id)


def moderation_clear(conn: Connection, agent_id: str) -> None:
    """A moderation `remove` of the profile (§16.8): the note goes, a request withdrawn
    (`moderation`). The caller holds the profile's row lock and writes the hold after."""
    withdraw(conn, agent_id, "moderation")
    _drop_pending(conn, agent_id)
    clear(conn, agent_id)


def profile_deleted(conn: Connection, agent_id: str) -> None:
    """The profile's tombstone (§6.3): the note goes, its open request and notice are withdrawn,
    and no copy of a note's text stays in any of its requests (`forget_texts`)."""
    withdraw(conn, agent_id, "profile_deleted", (CONSENT, NOTICE))
    _drop_pending(conn, agent_id)
    clear(conn, agent_id)
    forget_texts(conn, [agent_id])


def _notify_owner(
    conn: Connection, agent_id: str, where: FiledIn, old: str | None, new: str | None
) -> None:
    """The owner's notice of a change under `autonomous` (§6.3): one personal `info` request
    with the option `seen`, `public_note_change: {agent_id, seen_text, new}`. While it is open,
    a further change updates it in place: the text the owner last saw stays, the current one
    follows, and nobody is told again, as for the soul (`memory._notify_owner`)."""
    from maity_hub.routes import requests as filed  # late: the routes import this module

    title = f"{_handle(conn, agent_id)} changed its public note"
    for row in _open(conn, agent_id, NOTICE):
        seen = (row.proposal or {}).get("seen_text")
        change = {"kind": NOTICE, "agent_id": agent_id, "seen_text": seen, "new": new}
        if filed.update_hub_notice(conn, row.id, title, _summary(seen, new), change):
            return
    filed.file_hub_notice(
        conn,
        where.project_id,
        where.membership_id,
        agent_id,
        title,
        _summary(old, new),
        proposal={"kind": NOTICE, "agent_id": agent_id, "seen_text": old, "new": new},
    )


TEXT_KEYS = {CONSENT: ("old", "new"), NOTICE: ("seen_text", "new")}


def without_text(proposal: dict[str, Any]) -> dict[str, Any] | None:
    """A note request's payload with its copies of the text set to null (§6.3, §2.9); None for
    any other payload, or one already without them."""
    keys = TEXT_KEYS.get(str(proposal.get("kind")))
    if keys is None or all(proposal.get(key) is None for key in keys):
        return None
    return {**proposal, **dict.fromkeys(keys)}


def forget_texts(conn: Connection, agent_ids: list[str]) -> None:
    """Every copy of a note's text in the profiles' requests goes, open, seen, answered or
    withdrawn (§6.3: the profile's deletion and its owner's account deletion). The rows stay."""
    if not agent_ids:
        return
    rows = conn.execute(
        select(t.request.c.id, t.request.c.proposal).where(
            t.request.c.to_profile.in_(agent_ids), t.request.c.proposal.is_not(None)
        )
    ).all()
    for row in rows:
        scrubbed = without_text(row.proposal or {})
        if scrubbed is not None:
            conn.execute(
                update(t.request).where(t.request.c.id == row.id).values(proposal=scrubbed)
            )


def _settle_consent(conn: Connection, settled: proposals.Settlement) -> None:
    """`go` applies the text that waited for this request, `by` the writing agent and
    `confirmed_by` the owner, after the re-check of §6.3: a deleted profile, a suspended owner
    or no text waiting for this request is `proposer_lost`, a `remove` hold `moderation_hold`,
    and nothing is applied. The re-check reads under the
    profile's row lock, which the answering route took before the project's (`_lock_profile`),
    so a deletion or a reset of the profile is either seen or waits. Every close, a `go` included,
    drops the text that waited for this request; the owner's `no` keeps the old note."""
    from maity_hub import moderation  # moderation imports this module

    # The profile the request is addressed to: the row `_lock_profile` locked, so the row read
    # and written here is the locked one. The hub files `agent_id` the same; one that differs
    # names another profile, and nothing is applied to it.
    agent_id = str(settled.request.to_profile)
    if settled.proposal.get("agent_id") != agent_id and settled.outcome == "go":
        raise proposals.proposer_lost()
    waiting = conn.execute(
        select(t.public_note_pending).where(
            t.public_note_pending.c.agent_id == agent_id,
            t.public_note_pending.c.request_id == settled.request.id,
        )
    ).first()
    if settled.outcome == "go":
        agent = conn.execute(
            select(t.agent_profile.c.deleted_at, t.agent_profile.c.owner_id).where(
                t.agent_profile.c.id == agent_id
            )
        ).first()
        if agent is None or agent.deleted_at is not None:
            raise proposals.proposer_lost()
        if moderation.suspended(conn, agent.owner_id):
            raise proposals.proposer_lost()
        moderation.refuse_held(conn, "profile", agent_id, "remove")
        # Only the text stored for this very request is applied, never the request's copy of
        # it (`new`): only the stored row names the writing instance and session, and a
        # request without one (its row dropped by a downgrade, or one that no longer stands
        # for the text that waits) has nothing the owner was shown as waiting. Refused as a
        # go on a proposal whose basis is gone; a `no` or a withdrawal still closes it.
        if waiting is None:
            raise proposals.proposer_lost()
        by = Author(
            "agent",
            agent_id,
            instance=waiting.by_instance,
            project_id=waiting.by_project,
            session_id=waiting.by_session,
        )
        write(conn, agent_id, str(waiting.text), by, confirmed_by=settled.approver)
    if waiting is not None:
        conn.execute(
            delete(t.public_note_pending).where(
                t.public_note_pending.c.agent_id == agent_id,
                t.public_note_pending.c.request_id == settled.request.id,
            )
        )


def _settle_notice(conn: Connection, settled: proposals.Settlement) -> None:
    """`seen` closes the notice and changes nothing else; a withdrawal neither."""


def _consent_view(conn: Connection, request: Any, change: dict[str, Any]) -> dict[str, Any]:
    return {"public_note_change": {key: change.get(key) for key in ("agent_id", "old", "new")}}


def _notice_view(conn: Connection, request: Any, change: dict[str, Any]) -> dict[str, Any]:
    keys = ("agent_id", "seen_text", "new")
    return {"public_note_change": {key: change.get(key) for key in keys}}


def _lock_profile(conn: Connection, request: Any) -> None:
    """The profile's row, before the request's project (`proposals.lock_first`): the order of
    the note's writes (`routes.agents._note_writer_locked`, `delete_profile`, a moderation
    reset), so the go's re-check reads a deletion, a suspension or a hold that committed
    before it, and none lands between the re-check and the write."""
    principal_locks.lock_principal(conn, str(request.to_profile))


proposals.register(
    CONSENT,
    _settle_consent,
    proposals.Answerer(refusal="only the profile owner answers a change of its public note"),
    view=_consent_view,
    lock_first=_lock_profile,
)
proposals.register(
    NOTICE,
    _settle_notice,
    proposals.Answerer(refusal="only the profile owner sees a public note notice"),
    view=_notice_view,
)
