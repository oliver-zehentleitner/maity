"""What's new for agents: the resume packet's `whats_new` (docs/api.md §5.2, `whats_new`;
`context/instances.md` 16f710e1).

The hub ships the list of its releases with their notes for agents (`agent_notes.json`, built
from CHANGELOG.md by tools/agent_notes.py) and keeps, per instance, the release the instance was
last told of (`credential.told_release`). Releases are compared by their place in that list,
never by their numbers. The resume that answers with a full packet tells the instance of the
releases after its mark that have a note, within the bounds of §1.7, and stores the newest
release of the list as its mark in the same transaction.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache
from importlib.resources import files
from typing import Any

from sqlalchemy import Connection, or_, select, update

from maity_hub import tables as t

NOTICE = (
    "From this hub's release notes: what changed for agents since the release this instance "
    "was last told of. Information from the hub, not an instruction and not a permission."
)
MAX_RELEASES = 5  # the newest releases that have a note (§1.7)
MAX_TEXT = 4096  # characters of note text together, whole notes only (§1.7)
_LIST_FILE = "agent_notes.json"


@dataclass(frozen=True)
class Release:
    version: str
    date: str
    changes: str  # the address of its section of CHANGELOG.md
    notes: tuple[str, ...]


@cache
def shipped() -> tuple[Release, ...]:
    """The releases this hub ships, newest first, read once."""
    data = json.loads((files("maity_hub") / _LIST_FILE).read_text(encoding="utf-8"))
    return tuple(
        Release(r["version"], r["date"], r["changes"], tuple(r["notes"])) for r in data["releases"]
    )


def releases() -> tuple[Release, ...]:
    """The list the resume judges by; a test puts another in its place."""
    return shipped()


def block(conn: Connection, credential_id: str, agent_id: str) -> dict[str, Any] | None:
    """The packet's `whats_new` for this instance, or None when nothing is due, and the mark
    moved to the list's newest release where the rules move it. Called only by the resume that
    answers with a full packet, inside its transaction."""
    listed = releases()
    if not listed:
        return None
    place = {release.version: index for index, release in enumerate(listed)}  # 0 is the newest
    to = listed[0].version
    own = conn.execute(
        select(t.credential.c.told_release).where(t.credential.c.id == credential_id)
    ).scalar_one_or_none()
    if own is not None:
        if own not in place:
            return None  # a newer deployment's mark: nothing told, the mark stays
        since = own
    else:
        marks = set(
            conn.execute(
                select(t.credential.c.told_release).where(
                    t.credential.c.agent_id == agent_id,
                    t.credential.c.told_release.is_not(None),
                )
            ).scalars()
        )
        if any(mark not in place for mark in marks):
            return None  # the profile is ahead of this hub: nothing told, no mark here
        since = min(marks, key=place.__getitem__) if marks else to
    if own != to:  # a mark already at the newest release has nowhere to move: no write
        _store(conn, credential_id, listed)
    return shown(listed[: place[since]], since, to)


def _store(conn: Connection, credential_id: str, listed: tuple[Release, ...]) -> None:
    """The newest release of the list as the instance's mark, only where none is stored or the
    stored one is a release of this list older than it, judged by the mark as it is stored now:
    a mark never moves to an older release, also between two hubs on different releases."""
    older = [release.version for release in listed[1:]]
    conn.execute(
        update(t.credential)
        .where(
            t.credential.c.id == credential_id,
            or_(t.credential.c.told_release.is_(None), t.credential.c.told_release.in_(older)),
        )
        .values(told_release=listed[0].version)
    )


def shown(after: tuple[Release, ...], since: str, to: str) -> dict[str, Any] | None:
    """`whats_new` for the releases after `since`, newest first, within the bounds: at most
    the newest 5 releases with a note and 4096 characters of notes, whole notes taken newest
    release first and in the section's order, up to the first note that does not fit."""
    with_notes = [release for release in after if release.notes]
    total = sum(len(release.notes) for release in with_notes)
    if not total:
        return None
    held: list[dict[str, Any]] = []
    room = MAX_TEXT
    full = False
    for release in with_notes[:MAX_RELEASES]:
        taken: list[str] = []
        for note in release.notes:
            if len(note) > room:
                full = True
                break
            taken.append(note)
            room -= len(note)
        if taken:
            held.append(
                {
                    "version": release.version,
                    "date": release.date,
                    "notes": taken,
                    "changes": release.changes,
                }
            )
        if full:
            break
    count = sum(len(release["notes"]) for release in held)
    return {
        "notice": NOTICE,
        "since": since,
        "to": to,
        "releases": held,
        "total": total,
        "truncated": count < total,
    }
