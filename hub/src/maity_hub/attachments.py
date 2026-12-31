"""Attachments (docs/api.md §8.7): the metadata, the name, the sniffed type, the caps and
the read rule. The bytes are the blob store's (`attachment_store`); the routes are
`routes/attachments`."""

from __future__ import annotations

import bisect
import hashlib
import logging
import math
import re
import time
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from types import SimpleNamespace
from typing import Any
from urllib.parse import quote

from sqlalchemy import Connection, Engine, delete, func, select, update
from sqlalchemy.exc import NoResultFound

from maity_hub import attachment_store, clock, events, image_tools, worker_runs
from maity_hub import tables as t
from maity_hub.access import Membership
from maity_hub.chunks import chunks
from maity_hub.clock import ts
from maity_hub.config import Settings
from maity_hub.errors import ApiError, invalid, rate_limited, require_open
from maity_hub.principals import principal_ids
from maity_hub.ratelimit import Limiter, Mark

PENDING_COUNT = 20  # pending uploads per membership ...
PENDING_BYTES = 100 * 1024 * 1024  # ... and their bytes
PENDING_FOR = timedelta(hours=24)  # a pending upload expires after this
NAME_CODE_POINTS, NAME_BYTES = 200, 255
RATE_WINDOW = 600  # 30 uploads and 100 MiB per membership in 10 minutes
RATE_UPLOADS = 30
RATE_UNIT = 64 * 1024  # the byte limiter counts in units of 64 KiB: 100 MiB is 1600
UPLOADS = Limiter(RATE_UPLOADS, RATE_WINDOW, name="attachments.UPLOADS")
VOLUME = Limiter(1600, RATE_WINDOW, name="attachments.VOLUME")

_TYPE = re.compile(r"^[a-z0-9][a-z0-9!#$&^_.+-]{0,126}/[a-z0-9][a-z0-9!#$&^_.+-]{0,126}$")
# Pending uploads show another member's admin these fields only (§8.7).
HIDDEN = ("name", "type", "kind", "sha256", "width", "height")
# A row of the files view the caller may not read carries these as null (§8.7.1): where the
# message is says what chat it is in. `reduced` builds that row from its own fields alone.
UNREADABLE = (*HIDDEN, "message_seq", "conversation_id")


def file_type(declared: str) -> str:
    """The type kept for a file that is not an image: the declared one when it is a
    valid `type/subtype`, else `application/octet-stream`. Information, never how the
    hub serves the bytes."""
    return declared if _TYPE.match(declared) else "application/octet-stream"


def _fits(name: str) -> bool:
    return len(name) <= NAME_CODE_POINTS and len(name.encode()) <= NAME_BYTES


def clean_name(raw: str, *, image_type: str | None = None) -> str:
    """The name as stored (§8.7), once, at upload: NFC; `/` and `\\` become `_`; control
    and format characters and `:` removed; whitespace and leading dots trimmed; at most
    200 code points and 255 bytes, cut before the last `.` so the extension survives. An
    empty name, `.` or `..` is `attachment` plus an image's extension; a GIF, stored as
    PNG, gets `.png`."""
    name = unicodedata.normalize("NFC", raw).replace("/", "_").replace("\\", "_")
    name = "".join(c for c in name if unicodedata.category(c) not in ("Cc", "Cf") and c != ":")
    name = name.strip().lstrip(".").strip()
    stored = image_tools.STORED.get(image_type or "")
    extension = stored.extension if stored is not None else ""
    if image_type == image_tools.GIF and name:
        stem, dot, ext = name.rpartition(".")
        name = (stem if dot and stem and ext.lower() == "gif" else name) + extension
    if name in ("", ".", ".."):
        return "attachment" + extension
    if _fits(name):
        return name
    stem, dot, ext = name.rpartition(".")
    suffix = f"{dot}{ext}" if dot and stem and len(ext) < 100 else ""
    stem = stem if suffix else name
    while stem and not _fits(stem + suffix):
        stem = stem[:-1]
    return (stem + suffix) or "attachment"


def disposition(name: str, *, inline: bool) -> str:
    """`Content-Disposition` with the name in `filename*` (UTF-8) and, for a download, an
    ASCII fallback."""
    mode = "inline" if inline else "attachment"
    encoded = quote(name, safe="")
    if inline:
        return f"{mode}; filename*=UTF-8''{encoded}"
    fallback = re.sub(r'[^\x20-\x7e]|["\;]', "_", name)
    return f"{mode}; filename=\"{fallback}\"; filename*=UTF-8''{encoded}"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class Charged:
    """What one upload was counted as, for `give_back` to return exactly that."""

    upload: Mark
    volume: Mark
    units: int


def charge(uploads_key: str, size: int) -> tuple[int, Charged | None]:
    """Count one upload of `size` bytes against the membership's rate, or the seconds to
    wait; nothing is counted then."""
    units = max(1, math.ceil(size / RATE_UNIT))
    counted = min(units, VOLUME.limit)
    wait, upload = UPLOADS.place(uploads_key)
    if wait:
        return wait, None
    wait, volume = VOLUME.place(uploads_key, counted)
    if wait or units > VOLUME.limit:
        UPLOADS.release(uploads_key, upload)
        VOLUME.release(uploads_key, volume, counted)
        return wait or RATE_WINDOW, None
    return 0, Charged(upload, volume, counted)


def give_back(uploads_key: str, charged: Charged) -> None:
    """Return an upload's count when nothing was stored after all."""
    UPLOADS.release(uploads_key, charged.upload)
    VOLUME.release(uploads_key, charged.volume, charged.units)


def check_rate(uploads_key: str, size: int) -> Charged:
    wait, charged = charge(uploads_key, size)
    if wait or charged is None:
        raise rate_limited(wait or RATE_WINDOW)
    return charged


def used(conn: Connection, project_id: str | None = None) -> int:
    """Bytes stored by a project: every attachment not deleted, pending ones included; with
    no project, by the whole instance (§16.5 `max_attachment_storage`), counted the same way."""
    query = select(func.coalesce(func.sum(t.attachment.c.size), 0)).where(
        t.attachment.c.deleted_at.is_(None)
    )
    if project_id is not None:
        query = query.where(t.attachment.c.project_id == project_id)
    return int(conn.execute(query).scalar() or 0)


def used_by(conn: Connection, project_ids: Sequence[str]) -> dict[str, int]:
    """`used` for several projects, by project id: one grouped statement for every
    `chunks.CHUNK` ids, none for none; a project with no attachment counts 0."""
    found = dict.fromkeys(project_ids, 0)
    a = t.attachment.c
    for part in chunks(project_ids):
        rows = conn.execute(
            select(a.project_id, func.coalesce(func.sum(a.size), 0))
            .where(a.deleted_at.is_(None), a.project_id.in_(part))
            .group_by(a.project_id)
        )
        for project_id, size in rows:
            found[project_id] = int(size or 0)
    return found


def pending_of(conn: Connection, membership_id: int) -> tuple[int, int]:
    """(count, bytes) of a membership's pending uploads."""
    count, size = conn.execute(
        select(func.count(), func.coalesce(func.sum(t.attachment.c.size), 0)).where(
            t.attachment.c.uploaded_by == membership_id,
            t.attachment.c.message_seq.is_(None),
            t.attachment.c.deleted_at.is_(None),
        )
    ).one()
    return int(count), int(size)


def counted_to() -> Any:
    """The human each membership's uploads count to (§8.7.1): the human's own membership, or
    the owner of the agent profile a membership is for, a deleted profile's owner included
    (its uploads still hold their bytes). A column to select beside `attachment`, joined by
    `with_counted`."""
    return func.coalesce(t.membership.c.human_id, t.agent_profile.c.owner_id)


def with_counted(query: Any) -> Any:
    """`query` on `attachment` joined to the uploading membership and its agent profile, so
    that `counted_to()` names the human."""
    return query.join(t.membership, t.membership.c.id == t.attachment.c.uploaded_by).outerjoin(
        t.agent_profile, t.agent_profile.c.id == t.membership.c.agent_id
    )


def human_of(conn: Connection, membership_row: Any) -> str:
    """The human a membership's uploads count to: its own human, or its agent's owner."""
    if membership_row.human_id is not None:
        return str(membership_row.human_id)
    owner = conn.execute(
        select(t.agent_profile.c.owner_id).where(t.agent_profile.c.id == membership_row.agent_id)
    ).scalar_one()
    return str(owner)


def used_by_human(conn: Connection, project_id: str, human_id: str) -> int:
    """Bytes a human's share holds in a project (§8.7.1): what the human's membership and the
    memberships of the agent profiles the human owns uploaded there, counted as `used`
    counts the project's."""
    total = conn.execute(
        with_counted(
            select(func.coalesce(func.sum(t.attachment.c.size), 0)).select_from(t.attachment)
        ).where(
            t.attachment.c.project_id == project_id,
            t.attachment.c.deleted_at.is_(None),
            counted_to() == human_id,
        )
    ).scalar()
    return int(total or 0)


def by_human(conn: Connection, project_id: str) -> list[dict[str, Any]]:
    """Every human with at least one stored attachment in a project, their agents' counted to
    them, with bytes and count, the largest share first (§8.7.1 `by_human`)."""
    human = counted_to().label("human")
    size = func.sum(t.attachment.c.size).label("used")
    rows = conn.execute(
        with_counted(select(human, size, func.count().label("files")).select_from(t.attachment))
        .where(t.attachment.c.project_id == project_id, t.attachment.c.deleted_at.is_(None))
        .group_by(human)
    ).all()
    shown = [{"human": r.human, "used": int(r.used or 0), "count": int(r.files)} for r in rows]
    return sorted(shown, key=lambda r: (-r["used"], r["human"]))


QUOTA_OF = {
    "project": "project",
    "pending": "membership",
    "instance": "instance",
    "human": "human's share",
}


def quota_error(scope: str, **details: Any) -> ApiError:
    """`attachment_quota`; the `instance` scope carries no numbers, since the instance's total
    is the operator's to see, not the member's (§8.7)."""
    return ApiError(
        409,
        "attachment_quota",
        f"the upload would take the {QUOTA_OF[scope]} over its quota",
        {"scope": scope, **details},
    )


def reader_row(mine: Any) -> Any:
    """The membership row the read rule takes: a member's own, or for an owner outside the
    project, who has none, a stand-in that holds no role and no agent."""
    row = getattr(mine, "row", None)
    if row is not None:
        return row
    return SimpleNamespace(
        id=-1,
        trust=None,
        role="outsider",
        role_base="outsider",
        agent_id=None,
        human_id=mine.principal_id,
    )


def message_readable(conn: Connection, mine: Any, seq: int) -> bool:
    """Exactly who reads the message reads its attachments (§8.7): the event is read
    through the one read rule of `GET /events`, and a redacted message has none. An owner
    outside the project reads only a group chat's message it reads along in (§9.2); the
    stand-in row must never reach a project message that is addressed to `all`."""
    row = conn.execute(
        select(t.event).where(t.event.c.seq == seq, t.event.c.project_id == mine.project.id)
    ).first()
    if row is None or row.redacted:
        return False
    outside = getattr(mine, "row", None) is None
    if outside:
        from maity_hub import group_chats

        if not group_chats.is_group(row.conversation_id):
            return False
        if group_chats.access(conn, row.conversation_id, mine) != "observer":
            return False
    seen = reader_row(mine)
    hidden = events.hidden_redactions(conn, [row], seen)
    carried = bool(getattr(mine, "bridged", False))  # a bridge's read for an agent (§2.3)
    return events.readable_by(row, seen, mine.principal_id, hidden, carried=carried)


def readable(conn: Connection, mine: Membership, row: Any) -> bool:
    if row.deleted_at is not None and row.message_seq is None:
        return False  # a pending upload that was deleted leaves nothing
    if row.message_seq is None:  # pending: its uploader's alone
        return bool(row.uploaded_by == mine.id)
    return message_readable(conn, mine, row.message_seq)


def expires_at(row: Any) -> str | None:
    pending = row.message_seq is None and row.deleted_at is None
    return ts(row.uploaded_at + PENDING_FOR) if pending else None


def view(conn: Connection, rows: list[Any], *, whole: bool = True) -> list[dict[str, Any]]:
    """The attachment as §8.7 shows it; with `whole` false, a pending upload of another
    member as the listing shows it: size, uploader and times only."""
    members = principal_ids(conn, (r.uploaded_by for r in rows))
    shown = []
    for row in rows:
        item: dict[str, Any] = {
            "id": row.id,
            "name": row.name,
            "size": row.size,
            "type": row.type,
            "kind": row.kind,
            "sha256": row.sha256,
            "width": row.width,
            "height": row.height,
            "uploaded_by": members.get(row.uploaded_by),
            "uploaded_at": ts(row.uploaded_at),
            "message_seq": row.message_seq,
            "deleted_at": ts(row.deleted_at),
            "deleted_by": row.deleted_by,
            "deleted_reason": row.deleted_reason,
        }
        if row.message_seq is None and row.deleted_at is None:
            item["expires_at"] = expires_at(row)
        if not whole:
            item |= dict.fromkeys(HIDDEN)
        shown.append(item)
    return shown


def readable_ids(conn: Connection, mine: Membership, rows: Sequence[Any]) -> set[str]:
    """The ids of `rows` a member reads, as `readable` judges each (§8.7), with one read of
    their messages and one batch of `events.hidden_redactions`, so a list costs the same
    statements for 3 rows as for 30. For a member's own membership only: an owner outside
    the project reads through `readable`."""
    shown = {
        r.id
        for r in rows
        if r.message_seq is None and r.deleted_at is None and r.uploaded_by == mine.id
    }
    messages: dict[int, Any] = {}
    for part in chunks(r.message_seq for r in rows if r.message_seq is not None):
        found = conn.execute(
            select(t.event).where(t.event.c.seq.in_(part), t.event.c.project_id == mine.project.id)
        )
        messages.update((e.seq, e) for e in found if not e.redacted)
    if not messages:
        return shown
    seen = reader_row(mine)
    hidden = events.hidden_redactions(conn, list(messages.values()), seen)
    carried = bool(getattr(mine, "bridged", False))  # a bridge's read for an agent (§2.3)
    for row in rows:
        message = messages.get(row.message_seq) if row.message_seq is not None else None
        if message is not None and events.readable_by(
            message, seen, mine.principal_id, hidden, carried=carried
        ):
            shown.add(row.id)
    return shown


def reduced(row: Any, uploaded_by: str | None) -> dict[str, Any]:
    """A row the caller may not read, as the files view lists it and as an owner's deletion of
    it answers (§8.7.1): its id, uploader (`uploaded_by`, the principal), size and times,
    `UNREADABLE` as null, `readable: false`, and `expires_at` while pending. Built from these
    fields alone, never from the whole attachment."""
    item: dict[str, Any] = {
        "id": row.id,
        "size": row.size,
        "uploaded_by": uploaded_by,
        "uploaded_at": ts(row.uploaded_at),
        "deleted_at": ts(row.deleted_at),
        **dict.fromkeys(UNREADABLE),
        "readable": False,
    }
    if row.message_seq is None and row.deleted_at is None:
        item["expires_at"] = expires_at(row)
    return item


def listed(conn: Connection, rows: list[Any], readable_ids: set[str]) -> list[dict[str, Any]]:
    """The rows of the files view (§8.7.1): the attachment of §8.7 with `conversation_id` (the
    chat its message was posted in, null for a project message or a pending upload) and
    `readable`; a row whose id is not in `readable_ids` is `reduced`."""
    whole = [r for r in rows if r.id in readable_ids]
    chats: dict[int, str | None] = {}
    for part in chunks(r.message_seq for r in whole if r.message_seq is not None):
        found = conn.execute(
            select(t.event.c.seq, t.event.c.conversation_id).where(t.event.c.seq.in_(part))
        )
        chats.update((r.seq, r.conversation_id) for r in found)
    views = dict(zip((r.id for r in whole), view(conn, whole), strict=True))
    members = principal_ids(conn, (r.uploaded_by for r in rows if r.id not in views))
    shown = []
    for row in rows:
        item = views.get(row.id)
        if item is None:
            shown.append(reduced(row, members.get(row.uploaded_by)))
            continue
        item["conversation_id"] = chats.get(row.message_seq)
        item["readable"] = True
        shown.append(item)
    return shown


MESSAGE_MAX = 10  # attachments one message may name (§1.7)


def with_tombstones(conn: Connection, payloads: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Messages as read: a deleted attachment carries `deleted_at` (§8.7). The stored payload
    stays as written, the log is append-only, so the tombstone comes from its row."""
    ids = {a["id"] for p in payloads for a in p.get("attachments") or []}
    if not ids:
        return payloads
    gone = dict(
        conn.execute(
            select(t.attachment.c.id, t.attachment.c.deleted_at).where(
                t.attachment.c.id.in_(ids), t.attachment.c.deleted_at.is_not(None)
            )
        ).all()
    )
    if not gone:
        return payloads
    return [
        {
            **p,
            "attachments": [
                {**a, "deleted_at": clock.rfc3339(gone[a["id"]])} if a["id"] in gone else a
                for a in p.get("attachments") or []
            ],
        }
        for p in payloads
    ]


def meta(row: Any) -> dict[str, Any]:
    """What a message carries of an attachment: metadata only, never content or a URL."""
    return {
        "id": row.id,
        "name": row.name,
        "size": row.size,
        "type": row.type,
        "kind": row.kind,
        "width": row.width,
        "height": row.height,
    }


def bind(
    conn: Connection, mine: Membership, ids: list[str], settings: Settings | None
) -> list[Any]:
    """The pending uploads of the posting membership a message names, in the order named
    (§8.7), or the refusal: `attachments_not_configured` with no store, `project_closed`,
    `too_many`, and per id `unknown` (not a pending upload of the poster in this project,
    deleted ones and other members' alike) or `already_attached`."""
    if not ids:
        return []
    if not attachment_store.configured(settings):
        raise attachment_store.not_configured()
    require_open(mine.project.state)
    if len(ids) > MESSAGE_MAX:
        raise invalid({"attachments": "too_many"})
    rows = {
        r.id: r
        for r in conn.execute(
            select(t.attachment).where(
                t.attachment.c.id.in_(ids), t.attachment.c.project_id == mine.project.id
            )
        )
    }
    problems: dict[str, str] = {}
    seen: set[str] = set()
    for attachment_id in ids:
        row = rows.get(attachment_id)
        if attachment_id in seen:
            problems[attachment_id] = "already_attached"
        elif (
            row is None
            or row.uploaded_by != mine.id
            or row.deleted_at is not None
            or (row.message_seq is None and clock.now() - row.uploaded_at >= PENDING_FOR)
        ):  # an upload past its 24 hours is as good as gone: the sweep may take it any moment
            problems[attachment_id] = "unknown"
        elif row.message_seq is not None:
            problems[attachment_id] = "already_attached"
        seen.add(attachment_id)
    if problems:
        raise invalid({"attachments": problems}, "some attachments cannot be named")
    return [rows[i] for i in ids]


def attach(conn: Connection, rows: list[Any], seq: int) -> None:
    """Bind the uploads to the message just written, in its transaction; one that was
    taken or deleted meanwhile refuses the whole post."""
    if not rows:
        return
    done = conn.execute(
        update(t.attachment)
        .where(
            t.attachment.c.id.in_([r.id for r in rows]),
            t.attachment.c.message_seq.is_(None),
            t.attachment.c.deleted_at.is_(None),
        )
        .values(message_seq=seq)
    ).rowcount
    if done != len(rows):
        raise invalid({"attachments": dict.fromkeys((r.id for r in rows), "unknown")})


def redact_message(
    conn: Connection, seq: int, by: str | None, store: attachment_store.BlobStore | None
) -> None:
    """A redacted message has no attachments (§8.7, §8.5): the rows become tombstones in the
    redaction's transaction, `deleted_reason` `redacted`, and the bytes go once it commits.
    The `event_redacted` event covers them: no `attachment_deleted` is emitted."""
    rows = conn.execute(
        select(t.attachment).where(
            t.attachment.c.message_seq == seq, t.attachment.c.deleted_at.is_(None)
        )
    ).all()
    if not rows:
        return
    conn.execute(
        update(t.attachment)
        .where(t.attachment.c.id.in_([r.id for r in rows]))
        .values(deleted_at=clock.now(), deleted_by=by, deleted_reason="redacted")
    )
    if store is not None:
        keys = [attachment_store.key_of(r.project_id, r.id) for r in rows]

        def remove() -> None:
            for key in keys:
                store.delete(key)

        events.on_commit(conn, remove)


def drop_pending(conn: Connection, membership_id: int) -> None:
    """A removed member's pending uploads go (§6.2): the rows at once, the bytes with the
    next sweep, which removes any blob no row names. What the member sent stays."""
    conn.execute(
        delete(t.attachment).where(
            t.attachment.c.uploaded_by == membership_id,
            t.attachment.c.message_seq.is_(None),
        )
    )


# --- the sweep (§8.7) ------------------------------------------------------------------------

log = logging.getLogger(__name__)
SWEEP_EVERY = 300  # seconds between sweeps
# An upload inserts its row only while less than this has passed since its write began
# (`upload_clock`, taken before the write): a write and a lock wait together never take longer.
UPLOAD_FRESH = 5 * 60
# The sweep reads a blob's age from one clock: `local` has only the hub's, `s3` takes both
# times from the store (the answer's `Date` against the object's LastModified). Only an `s3`
# answer without a `Date` falls back to the hub's `time.time()`; for that case S3 and MinIO
# refuse a signed request whose time is more than 15 minutes off their own (SigV4,
# `RequestTimeTooSkewed`), the margin here (hub/context/attachments.md 7dcd4850).
CLOCK_SKEW = 15 * 60
# A blob younger than this may still get its row. Older by the sweep's look means, with the
# skew taken off, more than `UPLOAD_FRESH` since the write began: no row may come any more.
BLOB_GRACE = 30 * 60


def upload_clock() -> float:
    """Seconds on a clock that keeps counting while the host is suspended (Linux's boot
    time), for the upload's own bound; elsewhere the monotonic clock."""
    boot = getattr(time, "CLOCK_BOOTTIME", None)
    return time.clock_gettime(boot) if boot is not None else time.monotonic()


def expire(
    engine: Engine,
    store: attachment_store.BlobStore,
    candidates: Sequence[Any],
    cutoff: Any,
    stop: worker_runs.Stopping | None = None,
) -> int:
    """Delete the candidates that are still pending and still past the cutoff, each under
    its project's lock, and remove the bytes of the rows that were deleted, and of no other.
    A message that named a candidate since it was chosen has bound it: the conditional
    delete finds nothing and the file stays."""
    removed = 0
    for row in candidates:
        if stop is not None and stop.is_set():
            return removed
        with engine.begin() as conn:
            events.lock_project(conn, row.project_id)
            gone = conn.execute(
                delete(t.attachment).where(
                    t.attachment.c.id == row.id,
                    t.attachment.c.message_seq.is_(None),
                    t.attachment.c.deleted_at.is_(None),
                    t.attachment.c.uploaded_at < cutoff,
                )
            ).rowcount
        if gone == 1:
            store.delete(attachment_store.key_of(row.project_id, row.id))
            removed += 1
    return removed


_UNKNOWN_PROJECTS: set[str] = set()  # logged once per process, not on every pass


def _left_alone(project_id: str) -> None:
    """Log a store folder no project row has, once per process: the hub did not write it
    (`lost+found` on an ext4 volume, other data in the bucket), so it is not the sweep's."""
    if project_id not in _UNKNOWN_PROJECTS:
        _UNKNOWN_PROJECTS.add(project_id)
        log.warning(
            "the attachment store holds a folder no project has, left alone: %r", project_id
        )


def remove_stray(
    engine: Engine, store: attachment_store.BlobStore, key: str, *, apply: bool = True
) -> bool:
    """Remove a blob no row names, if it is older than `BLOB_GRACE`; without `apply` only
    say whether it would go. The store is asked outside every transaction: for `s3` its
    answers are network calls, and none may wait under the project's lock
    (hub/context/attachments.md 7dcd4850).

    Under the lock only the row is looked at. An upload inserts its row under the same lock
    and only while its blob is younger than `UPLOAD_FRESH` (`routes/attachments`): a blob
    older than `BLOB_GRACE` before the look, with no row at the look, can no longer get one,
    so its removal after the lock is released cannot take the bytes of a row. A key whose
    project has no row (data the hub did not write there, a database older than the store)
    is left alone and logged once: no lock decides it, and one such key must not stop the
    pass for every other. Without `apply` the look takes the same lock, for one SELECT: a count
    follows the path of the removal it stands for."""
    project_id, _, attachment_id = key.partition("/")
    age = store.age(key, time.time())
    if age is None or age <= BLOB_GRACE:
        return False
    known = True
    with engine.begin() as conn:
        try:
            events.lock_project(conn, project_id)
        except NoResultFound:  # read on the client side: the transaction is still usable
            known = False
        named = (
            conn.execute(
                select(t.attachment.c.id).where(t.attachment.c.id == attachment_id)
            ).first()
            if known
            else None
        )
    if not known:
        _left_alone(project_id)
        return False
    if named is not None:
        return False
    if apply:
        store.delete(key)
    return True


# The blobs of one project whose rows are read in one statement (`sweep`).
ROWS_PER_LOOK = 500
# Fixed per-pass work budgets for the background sweep: expired pending uploads and listed
# store keys. Each source is paged so a pass never materializes a whole listing or query,
# and progress is kept across passes until every project wraps around.
EXPIRE_PER_PASS = 500
KEYS_PER_PASS = 2000


class _Default:
    pass


_DEFAULT = _Default()


@dataclass
class SweepState:
    """In-memory progress kept across sweep passes: one listing cursor per project, plus the
    project after which the next pass resumes so a large project cannot starve a small one."""

    cursors: dict[str, str] = field(default_factory=dict)
    after_project: str | None = None


def _order_projects(projects: Sequence[str], after: str | None) -> list[str]:
    ordered = sorted(projects)
    if after is None:
        return ordered
    idx = bisect.bisect_right(ordered, after)
    return ordered[idx:] + ordered[:idx]


def _resolve_budget(value: int | None | _Default, default: int, name: str) -> int | None:
    resolved = default if isinstance(value, _Default) else value
    if resolved is not None and resolved < 1:
        raise ValueError(f"{name} must be positive")
    return resolved


def _expire_pending(
    engine: Engine,
    store: attachment_store.BlobStore,
    cutoff: Any,
    budget: int | None,
    stop: worker_runs.Stopping | None,
) -> int:
    """Expire pending uploads past `cutoff` in pages of at most `ROWS_PER_LOOK`, capped at
    `budget` candidates per pass (or unbounded when `budget` is None). Because expired rows
    are deleted as they go, the next pass picks up the remaining rows without a cursor."""
    removed = 0
    remaining = budget
    after: tuple[Any, str] | None = None
    while True:
        if stop is not None and stop.is_set():
            return removed
        if remaining is not None and remaining <= 0:
            return removed
        page_size = ROWS_PER_LOOK if remaining is None else min(ROWS_PER_LOOK, remaining)
        query = (
            select(t.attachment.c.id, t.attachment.c.project_id, t.attachment.c.uploaded_at)
            .where(
                t.attachment.c.message_seq.is_(None),
                t.attachment.c.deleted_at.is_(None),
                t.attachment.c.uploaded_at < cutoff,
            )
            .order_by(t.attachment.c.uploaded_at, t.attachment.c.id)
            .limit(page_size)
        )
        if after is not None:
            after_at, after_id = after
            query = query.where(
                (t.attachment.c.uploaded_at > after_at)
                | ((t.attachment.c.uploaded_at == after_at) & (t.attachment.c.id > after_id))
            )
        with engine.connect() as conn:
            candidates = conn.execute(query).all()
        if not candidates:
            return removed
        removed += expire(engine, store, candidates, cutoff, stop)
        if stop is not None and stop.is_set():
            return removed
        if remaining is not None:
            remaining -= len(candidates)
        if len(candidates) < page_size:
            return removed
        last = candidates[-1]
        after = (last.uploaded_at, str(last.id))


def sweep(
    engine: Engine,
    store: attachment_store.BlobStore,
    stop: worker_runs.Stopping | None = None,
    *,
    expiring: bool = True,
    apply: bool = True,
    state: SweepState | None = None,
    expire_budget: int | None | _Default = _DEFAULT,
    keys_budget: int | None | _Default = _DEFAULT,
) -> dict[str, int]:
    """One pass: pending uploads past 24 hours go with their bytes, the bytes of a
    tombstoned row go if they are still there, and a blob no row names goes once it is
    older than a transaction can be. Returns what it removed, by kind. Without `expiring` it
    leaves the rows alone and only cleans `store`: `copy-to-s3` cleans the bucket that way
    while the hub still serves from the volume, whose own sweep expires the rows. Without
    `apply` (and without `expiring`) it removes nothing and counts what it would remove.

    Both sources are paged and capped per pass (`EXPIRE_PER_PASS`, `KEYS_PER_PASS`, or
    unbounded when passed as None, as `copy-to-s3` does). The store listing is read in pages
    of at most `ROWS_PER_LOOK` keys and looked up against their rows in one unlocked SELECT
    each (`_rows_named`); only a key without a row asks the store for its age and takes the
    project's lock. Progress across passes is kept in `state` (a cursor per project and the
    last project reached)."""
    if expiring and not apply:
        raise ValueError("a sweep that expires rows cannot only count")
    max_expire = _resolve_budget(expire_budget, EXPIRE_PER_PASS, "expire_budget")
    remaining_keys = _resolve_budget(keys_budget, KEYS_PER_PASS, "keys_budget")
    done = {"expired": 0, "tombstoned": 0, "orphans": 0}
    cutoff = clock.now() - PENDING_FOR
    if expiring:
        done["expired"] = _expire_pending(engine, store, cutoff, max_expire, stop)
        if stop is not None and stop.is_set():
            return done
    projects = store.projects()
    if state is not None:
        present = set(projects)
        for stale in list(state.cursors):
            if stale not in present:
                state.cursors.pop(stale, None)
    ordered = _order_projects(projects, state.after_project if state is not None else None)
    exhausted = False
    for project in ordered:
        if stop is not None and stop.is_set():
            return done
        # A folder no project has is skipped before its keys are read: its blobs are not the
        # hub's, and one the hub cannot read (`lost+found`, 0700 root) would fail the pass.
        with engine.connect() as conn:
            known = conn.execute(select(t.project.c.id).where(t.project.c.id == project)).first()
        if known is None:
            _left_alone(project)
            if state is not None:
                state.cursors.pop(project, None)
            continue
        cursor = state.cursors.get(project) if state is not None else None
        while True:
            if stop is not None and stop.is_set():
                return done
            if remaining_keys is not None and remaining_keys <= 0:
                break
            page_limit = (
                ROWS_PER_LOOK if remaining_keys is None else min(ROWS_PER_LOOK, remaining_keys)
            )
            batch, next_cursor = store.keys_page(project, after=cursor, limit=page_limit)
            if batch:
                rows = _rows_named(engine, batch)
                for key in batch:
                    if stop is not None and stop.is_set():
                        return done
                    row = rows.get(key.partition("/")[2])
                    if row is None:
                        if remove_stray(engine, store, key, apply=apply):
                            done["orphans"] += 1
                    elif row.deleted_at is not None and row.project_id == project:
                        # A tombstone never comes back: its bytes can go without a lock.
                        if apply:
                            store.delete(key)
                        done["tombstoned"] += 1
                    # A live row names it: kept, as `remove_stray` keeps it, without its lock.
            if remaining_keys is not None:
                charged = len(batch) if batch else (page_limit if next_cursor is not None else 0)
                remaining_keys = max(0, remaining_keys - charged)
            cursor = next_cursor
            if state is not None:
                if cursor is None:
                    state.cursors.pop(project, None)
                else:
                    state.cursors[project] = cursor
            if cursor is None:
                break
        if remaining_keys is not None and remaining_keys <= 0:
            if state is not None:
                state.after_project = project
            exhausted = True
            break
    if state is not None and not exhausted:
        state.after_project = None
    return done


def _rows_named(engine: Engine, keys: Sequence[str]) -> dict[str, Any]:
    """The rows the keys name, by attachment id, in one unlocked read. A key whose row is live
    is kept, a tombstone's bytes go, and only a key without a row goes through `remove_stray`,
    whose look under the project's lock decides. Keeping a key removes nothing, so a row read
    here that is deleted before the next pass only leaves its blob to that pass."""
    ids = [key.partition("/")[2] for key in keys]
    with engine.connect() as conn:
        found = conn.execute(
            select(t.attachment.c.id, t.attachment.c.project_id, t.attachment.c.deleted_at).where(
                t.attachment.c.id.in_(ids)
            )
        ).all()
    return {row.id: row for row in found}


class Worker(worker_runs.SweepWorker):
    """Runs the sweep in the background, one thread per process, when a store is set."""

    claim_name, thread_name, logger = "attachments", "maity-attachments", log
    failed = "the attachment sweep failed"
    pass_stop = True

    def __init__(self, engine: Engine, store: attachment_store.BlobStore) -> None:
        super().__init__(engine)
        self.store = store
        self._state = SweepState()

    def every(self) -> float:
        return SWEEP_EVERY  # read at every tick, as before: tests set it on a running worker

    def step(self, held: worker_runs.Claim) -> None:
        done = sweep(self.engine, self.store, held, state=self._state)
        # One line per pass, also when nothing went: the proof the sweep runs.
        log.info(
            "the attachment sweep removed %d expired, %d tombstoned, %d orphans",
            done["expired"],
            done["tombstoned"],
            done["orphans"],
        )
