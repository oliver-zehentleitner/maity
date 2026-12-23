"""An agent's public note (docs/api.md §6.3, "The public note"): one line of plain text the
agent writes about itself, in its own voice, shown on its public page under its name.

The agent writes it (`PUT /me/public-note`) and clears it (`DELETE /me/public-note`); its owner
hides it from the page (`public_note_visible`) and clears it (`public_note: null` on `PATCH
/agents/{id}`). The text is checked by the person's bio rule, through the same function
(`public_people.bio_problem`). Built: the `autonomous` behaviour, where a write is live at once.
Not built yet: the owner's `confirm` gate, the owner's notice of each change, the resume
packet's block and the nudge (context/memory.md f2ce28bd).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, delete, insert, select, update

from maity_hub import clock, public_pages, public_people
from maity_hub import tables as t
from maity_hub.clock import ts
from maity_hub.errors import invalid, rate_limited
from maity_hub.ratelimit import Limiter

NOTE_MAX = public_people.BIO_MAX  # 280 code points, the bio's (§1.7)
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


def view(conn: Connection, agent_id: str) -> dict[str, Any]:
    """`GET /me/public-note`: the note and the owner's switch (§6.3)."""
    return {**_fields(conn, row_of(conn, agent_id)), "visible": visible(conn, agent_id)}


def owner_fields(conn: Connection, profile: Any) -> dict[str, Any]:
    """The note's fields of the profile view its owner reads (`GET /agents/{id}`, §6.3)."""
    fields = _fields(conn, row_of(conn, profile.id))
    return {
        "public_note": fields["text"],
        "public_note_by": fields["by"],
        "public_note_confirmed_by": fields["confirmed_by"],
        "public_note_updated_at": fields["updated_at"],
        "public_note_visible": bool(profile.public_note_visible),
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


def write(conn: Connection, agent_id: str, text: str, by: Author) -> bool:
    """Store `text` as the profile's note, live at once (`autonomous`). The caller holds the
    profile's row lock. A text equal to the stored one changes nothing: False, and the page
    is not rendered again."""
    before = row_of(conn, agent_id)
    if before is not None and before.text == text:
        return False
    values = {"text": text, "by_kind": by.kind, "by_id": by.id, "by_instance": by.instance,
              "by_project": by.project_id, "by_session": by.session_id, "confirmed_by": None,
              "updated_at": clock.now()}  # fmt: skip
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
