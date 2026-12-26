"""`/projects/{owner}/{slug}/attachments` (docs/api.md §8.7, §8.7.1): upload, read, list,
the files view's usage, and delete.

An upload is raw bytes with the name in the query. An image is decoded and encoded again
outside the transaction, in the avatar decoder's process; the blob is written before the
transaction that inserts the row begins, outside the project's lock, and removed again when
that transaction does not commit. Reading asks the one question the message does: may this
caller read it.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Iterator
from typing import Any

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import Connection, Engine, delete, insert, select, update

from maity_hub import attachment_store as blobs
from maity_hub import (
    attachments,
    avatars,
    clock,
    group_chats,
    http_cache,
    idempotency,
    image_tools,
    limits,
    paging,
    principals,
)
from maity_hub import tables as t
from maity_hub.access import Membership, membership
from maity_hub.deps import AnyCaller, engine_of, settings_of
from maity_hub.errors import ApiError, forbidden, humans_only, invalid, not_found, require_open
from maity_hub.events import bigint, emit, lock_project, on_commit
from maity_hub.ids import new_id
from maity_hub.namespace import ProjectRoute
from maity_hub.routes.conversations import Outsider, reader
from maity_hub.routes.events import chat_parties
from maity_hub.scopes import in_admin_team

router = APIRouter(route_class=ProjectRoute)
log = logging.getLogger(__name__)


def _row(conn: Connection, mine: Membership, attachment_id: str) -> Any:
    found = conn.execute(
        select(t.attachment).where(
            t.attachment.c.id == attachment_id, t.attachment.c.project_id == mine.project.id
        )
    ).first()
    if found is None:
        raise not_found()
    return found


def load(conn: Connection, attachment_id: str) -> dict[str, Any]:
    row = conn.execute(select(t.attachment).where(t.attachment.c.id == attachment_id)).one()
    return attachments.view(conn, [row])[0]


def _readable(conn: Connection, mine: Membership, attachment_id: str) -> bool:
    """As its GET (§8.7): a pending upload its uploader's, a sent one its message's readers.
    The uploader's replay of an upload deleted since still shows it gone."""
    row = conn.execute(select(t.attachment).where(t.attachment.c.id == attachment_id)).one()
    if row.message_seq is None:
        return bool(row.uploaded_by == mine.id)
    return attachments.message_readable(conn, mine, row.message_seq)


idempotency.register(
    "attachment",
    idempotency.plain(load),
    idempotency.in_project(idempotency.column_of(t.attachment), _readable),
)


def _admin_human(mine: Membership) -> bool:
    return mine.kind == "human" and mine.may("members:admin")


# --- upload --------------------------------------------------------------------------------


def _require_post(mine: Any) -> None:
    """`events:post`, or a guest's: it sends attachments with its chat (§2.3, §8.7)."""
    if mine.trust != "guest":
        mine.require("events:post")


@router.post("/projects/{owner}/{slug}/attachments")
def upload(slug: str, request: Request, caller: AnyCaller) -> JSONResponse:
    engine = engine_of(request)
    settings = settings_of(request)
    with engine.begin() as conn:
        mine = membership(conn, caller, slug)
        _require_post(mine)
        blobs.store_of(settings)  # unconfigured: refused before the body is looked at
    replayed = idempotency.replay_first(engine, request, caller)
    if replayed is not None:  # a repeat is the stored answer: no decode, no count
        return replayed
    raw_name = request.query_params.get("name")
    if raw_name is None or not raw_name.strip():
        raise invalid({"name": "required"})
    data: bytes = request.scope["state"].get("body", b"")
    declared = image_tools.declared_type(request.headers.get("content-type"), jpg_alias=True)
    sniffed = image_tools.sniff(data, allow=image_tools.WITH_GIF)
    if sniffed is not None and declared != sniffed:
        raise invalid({"body": "unsupported_type"}, "the declared type does not name the image")
    require_open(mine.project.state)
    rate_key = str(mine.id)
    charged = attachments.check_rate(rate_key, len(data))  # the refund is this, whatever follows
    kind, width, height = "file", None, None
    kept_type = attachments.file_type(declared)
    if sniffed is not None:
        # The count bound before a decode that can take seconds; the bytes it keeps are known
        # only after it, so the quota and the byte bound wait for the check below.
        try:
            with engine.begin() as conn:
                _check_room(conn, mine, settings, None)
        except BaseException:  # a refusal or a failed read: nothing was decoded or stored
            attachments.give_back(rate_key, charged)
            raise
    try:
        if sniffed is not None:
            image = avatars.decode_attachment(
                settings, data, sniffed, holder=avatars.holder_of(caller)
            )
            data, kept_type, width, height, kind = (
                image.data,
                image.type,
                image.width,
                image.height,
                "image",
            )
    except ApiError as refused:
        # An image the decoder refused (undecodable, its size, its time) was decoded: it
        # counts, as a refused avatar does, or a stream of malformed images would run the
        # decoder for free. A call that found no decode slot ran nothing, and one whose decoder
        # was refused `no_new_privs` read no byte of the image (`decoder_unavailable`).
        if refused.code in ("rate_limited", "decoder_unavailable"):
            attachments.give_back(rate_key, charged)
        raise
    name = attachments.clean_name(raw_name, image_type=sniffed)
    store = blobs.store_of(settings)
    attachment_id = new_id("attachment")
    try:
        # The quota and the pending bounds before the store is written, without the lock: a
        # refusal costs no write. They are read again under the lock, right before the insert.
        with engine.begin() as conn:
            _check_room(conn, membership(conn, caller, slug), settings, len(data))
    except BaseException:
        if sniffed is None:  # nothing was stored or decoded: not counted
            attachments.give_back(rate_key, charged)
        raise  # an image was decoded: that counts, as a refused one does
    # The blob first, the row after (§8.7), and the blob outside every transaction: for `s3`
    # the write is a network call, and none may wait under the project's lock or hold a
    # database connection. The sweep leaves a blob without a row alone for `BLOB_GRACE`; the
    # row is inserted only while less than `UPLOAD_FRESH` has passed since the write began.
    # From the write on, the rate stays charged, whatever follows: even a write that failed
    # may have stored the bytes (a lost answer), so it is not given back.
    key = blobs.key_of(mine.project.id, attachment_id)
    started = attachments.upload_clock()
    try:
        store.put(key, data)
        if attachments.upload_clock() - started > attachments.UPLOAD_FRESH:
            raise ApiError(503, "upload_expired", "the upload took too long; send it again")
    except BaseException:
        _discard(store, key)
        raise

    def action(conn: Connection) -> idempotency.Outcome:
        project = lock_project(conn, membership(conn, caller, slug).project.id)
        # The decode took time: the right to post and the project's state are read again,
        # under the lock, right before the insert.
        locked = membership(conn, caller, slug)
        _require_post(locked)
        if locked.project.id != mine.project.id:  # the blob's key names the project it was for
            raise not_found()
        require_open(project.state)
        _check_room(conn, locked, settings, len(data))
        if attachments.upload_clock() - started > attachments.UPLOAD_FRESH:
            # The database did not take the row in time (a lock wait, retries); the sweep may
            # already count the blob as a stray, so no row may name it now (§8.7).
            log.warning("an upload waited too long for its row; refused, its blob removed")
            raise ApiError(503, "upload_expired", "the upload took too long; send it again")
        conn.execute(
            insert(t.attachment).values(
                id=attachment_id,
                project_id=locked.project.id,
                uploaded_by=locked.id,
                name=name,
                size=len(data),
                type=kept_type,
                kind=kind,
                sha256=attachments.digest(data),
                width=width,
                height=height,
                uploaded_at=clock.now(),
            )
        )
        return idempotency.Outcome(201, "attachment", attachment_id, load(conn, attachment_id))

    try:
        answer = idempotency.run(engine, request, caller, action)
    except BaseException:
        # An error does not prove the row is absent: a COMMIT whose answer was lost, or a
        # retry refused after an attempt that did commit, leaves a row that names this blob.
        _discard_unless_committed(engine, store, key, attachment_id)
        raise
    if json.loads(bytes(answer.body)).get("id") != attachment_id:
        # A concurrent call with the same key won: its answer, not this blob.
        _discard_unless_committed(engine, store, key, attachment_id)
    return answer


def _check_room(conn: Connection, mine: Any, settings: Any, size: int | None) -> None:
    """The membership's pending bounds, the share of the human its uploads count to, the
    project's limit and the instance's storage, in this order (§8.7, §8.7.1, §16.5), for
    `size` more bytes; with `size` None only the count of pending uploads.
    The instance's total is read under the project's lock only, not under one lock for the
    instance: concurrent uploads into different projects may pass it by at most the sizes of
    the other uploads in flight when the last of them to be accepted was checked (§8.7)."""
    count, held = attachments.pending_of(conn, mine.id)
    if count + 1 > attachments.PENDING_COUNT or held + (size or 0) > attachments.PENDING_BYTES:
        raise attachments.quota_error(
            "pending",
            used=held,
            quota=attachments.PENDING_BYTES,
            count=count,
            max=attachments.PENDING_COUNT,
        )
    if size is not None:
        human = attachments.human_of(conn, mine.row)
        share, source = limits.human_storage(conn, settings, human)
        if share is not None:
            mine_used = attachments.used_by_human(conn, mine.project.id, human)
            if mine_used + size > share:
                raise attachments.quota_error("human", used=mine_used, quota=share, source=source)
        quota = limits.project_storage(conn, settings, mine.project.id)
        used = attachments.used(conn, mine.project.id)
        if quota is not None and used + size > quota:
            raise attachments.quota_error("project", used=used, quota=quota)
        cap = limits.of(conn, settings, limits.STORAGE)
        if cap is not None and attachments.used(conn) + size > cap:
            raise attachments.quota_error("instance")


def _discard_unless_committed(
    engine: Engine, store: blobs.BlobStore, key: str, attachment_id: str
) -> None:
    """Remove the upload's blob only when a fresh read finds no row with its id. When the row
    is there, the blob is its bytes and stays; when the read fails, the blob stays too, and
    the sweep removes it after `BLOB_GRACE` if no row names it by then.

    The read waits for the project's lock first. The upload's transaction inserts its row
    under that lock and holds it until the server has ended it, also when the client has
    already given up on the answer (a dropped connection, a timeout): read without the lock,
    a COMMIT the server is still running would not be visible yet, and the blob of a row it
    then commits would go."""
    project_id = key.partition("/")[0]
    try:
        with engine.begin() as conn:
            lock_project(conn, project_id)
            found = conn.execute(
                select(t.attachment.c.id).where(t.attachment.c.id == attachment_id)
            ).first()
    except Exception:
        log.warning("an upload failed and its row could not be read; the sweep decides")
        return
    if found is not None:
        log.warning("an upload failed after its row was committed; its blob kept")
        return
    _discard(store, key)


def _discard(store: blobs.BlobStore, key: str) -> None:
    """Remove the blob of an upload whose row was never committed, after the transaction and
    outside its lock. When that fails too, the blob is one without a row, and the sweep
    removes it once it is older than `BLOB_GRACE`."""
    try:
        store.delete(key)
    except Exception:
        log.warning("an upload's blob could not be removed; the sweep removes it later")


# --- reading -------------------------------------------------------------------------------


# Before `…/attachments/{attachment_id}`: the first route that matches a path answers it.
@router.get("/projects/{owner}/{slug}/attachments/usage")
def usage(slug: str, request: Request, caller: AnyCaller) -> JSONResponse:
    """The files view's header (§8.7.1), for every member: the share of the caller's human
    (an agent reads its owner's), the calling membership's pending cap, the project's quota
    for `project:admin`, and the totals per human for a human with `members:admin`, with each of
    those humans by handle in `names` (the owner's decision req-bycbmc2adczf)."""
    settings = settings_of(request)
    blobs.store_of(settings)  # every attachment call: configured, or 409
    with engine_of(request).begin() as conn:
        mine = membership(conn, caller, slug)
        mine.require("project:read")
        human = attachments.human_of(conn, mine.row)
        value, source = limits.human_storage_shown(conn, settings, human)
        count, held = attachments.pending_of(conn, mine.id)
        project = None
        if mine.may("project:admin"):
            project = {
                "used": attachments.used(conn, mine.project.id),
                "quota": limits.project_storage(conn, settings, mine.project.id),
            }
        # `names` under the gate of `by_human`, and for exactly its humans: null where it is.
        shares = attachments.by_human(conn, mine.project.id) if _admin_human(mine) else None
        names = None if shares is None else principals.names_of(conn, [r["human"] for r in shares])
        return JSONResponse(
            {
                "mine": {
                    "used": attachments.used_by_human(conn, mine.project.id, human),
                    "quota": limits.cap_of(value),
                    "source": source,
                    "pending": {
                        "count": count,
                        "used": held,
                        "max_count": attachments.PENDING_COUNT,
                        "max_used": attachments.PENDING_BYTES,
                    },
                },
                "project": project,
                "by_human": shares,
                "names": names,
            }
        )


@router.get("/projects/{owner}/{slug}/attachments/{attachment_id}")
def get_attachment(
    slug: str, attachment_id: str, request: Request, caller: AnyCaller
) -> JSONResponse:
    blobs.store_of(settings_of(request))  # every attachment call: configured, or 409
    with engine_of(request).begin() as conn:
        mine = reader(conn, caller, slug)
        if isinstance(mine, Membership):
            mine.require("project:read")
        row = _row(conn, mine, attachment_id)
        if not attachments.readable(conn, mine, row):
            raise not_found()
        return JSONResponse(attachments.view(conn, [row])[0])


@router.get("/projects/{owner}/{slug}/attachments/{attachment_id}/content")
def get_content(slug: str, attachment_id: str, request: Request, caller: AnyCaller) -> Response:
    settings = settings_of(request)
    store = blobs.store_of(settings)  # also before a 304: configured, or 409
    with engine_of(request).begin() as conn:
        mine = reader(conn, caller, slug)
        if isinstance(mine, Membership):
            mine.require("project:read")
        row = _row(conn, mine, attachment_id)
        # Authorized first, and only then compared: no `304` for a caller who may not read.
        if row.deleted_at is not None or not attachments.readable(conn, mine, row):
            raise not_found()
    tag = f'"{row.sha256}"'
    headers = {**image_tools.NO_CACHE_HEADERS, "ETag": tag}
    if http_cache.not_modified(request, tag):
        return Response(status_code=304, headers=headers)
    blob = store.open(blobs.key_of(row.project_id, row.id))
    if blob is None:
        # The bytes may have gone since the row was read: a redaction or a deletion commits
        # and removes them. Read the row again; gone or unreadable now is `not_found`.
        with engine_of(request).begin() as conn:
            mine = reader(conn, caller, slug)
            again = _row(conn, mine, attachment_id)
            if again.deleted_at is not None or not attachments.readable(conn, mine, again):
                raise not_found()
        raise _not_matching()
    if row.kind == "image":
        inline = request.query_params.get("download") != "1"
        headers["Content-Disposition"] = attachments.disposition(row.name, inline=inline)
        media_type = row.type
    else:
        headers["Content-Disposition"] = attachments.disposition(row.name, inline=False)
        media_type = "application/octet-stream"
    if blob.size != row.size:
        blob.close()
        raise _not_matching()
    if row.size <= WHOLE:
        # Small enough to check before the first byte goes out: a mismatch is a plain 500.
        try:
            data = b"".join(blob)
        finally:
            blob.close()
        if hashlib.sha256(data).hexdigest() != row.sha256:
            raise _not_matching()
        return Response(content=data, media_type=media_type, headers=headers)
    headers["Content-Length"] = str(row.size)
    return StreamingResponse(_checked(blob, row.sha256), media_type=media_type, headers=headers)


# Up to this size the bytes are read whole and checked before the answer starts; above it
# they stream, and the check holds the last piece back (`_checked`).
WHOLE = 1024 * 1024


def _not_matching() -> ApiError:
    return ApiError(500, "internal", "the stored bytes do not match their digest")


def _checked(blob: blobs.Blob, sha256: str) -> Iterator[bytes]:
    """The blob's pieces, hashed as they pass. The last piece is held back until the whole
    digest is known: bytes that do not match their digest end the answer short of its
    `Content-Length`, so no client takes them for the attachment."""
    digest = hashlib.sha256()
    held: bytes | None = None
    try:
        for piece in blob:
            digest.update(piece)
            if held is not None:
                yield held
            held = piece
        if digest.hexdigest() != sha256:
            log.error("an attachment's stored bytes do not match their digest; answer cut short")
            raise blobs.StoreError("the stored bytes do not match their digest")
        if held is not None:
            yield held
    finally:
        blob.close()


STATUSES = ("pending", "attached", "all")
WHO = ("mine", "all")
SORTS = ("newest", "oldest", "size")


@router.get("/projects/{owner}/{slug}/attachments")
def list_attachments(slug: str, request: Request, caller: AnyCaller) -> JSONResponse:
    """§8.7 and §8.7.1. `status=pending` without `who` and `sort` is the pending list of §8.7,
    unchanged; any other combination is the files view's list."""
    blobs.store_of(settings_of(request))  # every attachment call: configured, or 409
    params = request.query_params
    status, who, sort = params.get("status"), params.get("who"), params.get("sort")
    errors = {
        name: "unknown"
        for name, value, allowed in (
            ("status", status, STATUSES),
            ("who", who, WHO),
            ("sort", sort, SORTS),
        )
        if value is not None and value not in allowed
    }
    if status is None:
        errors["status"] = "required"
    if errors:
        raise invalid(errors)
    limit_raw = params.get("limit", "50")
    if not limit_raw.isdigit() or not 1 <= int(limit_raw) <= 200:
        raise invalid({"limit": "out_of_range"})
    limit = int(limit_raw)
    if status == "pending" and who is None and sort is None:
        return _list_pending(slug, request, caller, limit)
    assert status is not None
    return _list_files(
        slug,
        request,
        caller,
        status,
        who or "mine",
        sort or ("oldest" if status == "pending" else "newest"),
        limit,
    )


def _list_pending(slug: str, request: Request, caller: Any, limit: int) -> JSONResponse:
    narrowed = request.query_params.get("uploaded_by")
    bound = paging.scope(uploaded_by=narrowed)
    cursor = request.query_params.get("cursor")
    with engine_of(request).begin() as conn:
        mine = membership(conn, caller, slug)
        mine.require("project:read")
        everyone = _admin_human(mine)
        if narrowed not in (None, mine.principal_id) and not everyone:
            if mine.kind == "agent" and in_admin_team(mine.trust, mine.role):
                raise humans_only("an agent never reads another member's pending uploads")
            raise forbidden("members:admin")
        query = select(t.attachment).where(
            t.attachment.c.project_id == mine.project.id,
            t.attachment.c.message_seq.is_(None),
            t.attachment.c.deleted_at.is_(None),
        )
        if not everyone or narrowed == mine.principal_id:
            query = query.where(t.attachment.c.uploaded_by == mine.id)
        elif narrowed is not None:
            query = query.where(
                t.attachment.c.uploaded_by.in_(
                    select(t.membership.c.id).where(
                        t.membership.c.project_id == mine.project.id,
                        (t.membership.c.agent_id == narrowed)
                        | (t.membership.c.human_id == narrowed),
                    )
                )
            )
        if cursor is not None:
            after_at, after_id = paging.uncursor(cursor, bound)
            query = query.where(
                (t.attachment.c.uploaded_at > after_at)
                | ((t.attachment.c.uploaded_at == after_at) & (t.attachment.c.id > after_id))
            )
        rows = conn.execute(
            query.order_by(t.attachment.c.uploaded_at, t.attachment.c.id).limit(limit + 1)
        ).all()
        page = rows[:limit]
        next_cursor = (
            paging.cursor(page[-1].uploaded_at, page[-1].id, bound) if len(rows) > limit else None
        )
        items = [attachments.view(conn, [row], whole=row.uploaded_by == mine.id)[0] for row in page]
        return JSONResponse({"items": items, "next_cursor": next_cursor})


def _refuse_all(mine: Membership) -> None:
    """`who=all` and the totals per human are for a human with `members:admin` (§8.7.1)."""
    if _admin_human(mine):
        return
    if mine.kind == "agent" and in_admin_team(mine.trust, mine.role):
        raise humans_only("an agent never reads what other members store")
    raise forbidden("members:admin")


def _counted_memberships(mine: Membership) -> Any:
    """The memberships of the project whose uploads count to the caller (§8.7.1): a human's
    own and those of the agent profiles the human owns; an agent's own alone."""
    m = t.membership.c
    if mine.kind != "human":
        return select(m.id).where(m.id == mine.id)
    return (
        select(m.id)
        .outerjoin(t.agent_profile, t.agent_profile.c.id == m.agent_id)
        .where(
            m.project_id == mine.project.id,
            (m.human_id == mine.principal_id) | (t.agent_profile.c.owner_id == mine.principal_id),
        )
    )


def _files_order(sort: str) -> tuple[Any, ...]:
    a = t.attachment.c
    if sort == "newest":
        return (a.uploaded_at.desc(), a.id.desc())
    if sort == "oldest":
        return (a.uploaded_at, a.id)
    return (a.size.desc(), a.id)


def _files_after(query: Any, sort: str, after: tuple[Any, str] | None) -> Any:
    """`query` after the row whose sort key is `after`, in the order of `sort`."""
    if after is None:
        return query
    a = t.attachment.c
    key, row_id = after
    if sort == "newest":
        return query.where((a.uploaded_at < key) | ((a.uploaded_at == key) & (a.id < row_id)))
    if sort == "oldest":
        return query.where((a.uploaded_at > key) | ((a.uploaded_at == key) & (a.id > row_id)))
    return query.where((a.size < key) | ((a.size == key) & (a.id > row_id)))


def _files_cursor(row: Any, sort: str, bound: str) -> str:
    if sort == "size":
        return paging.after_cursor(f"{row.size}:{row.id}", bound)
    return paging.cursor(row.uploaded_at, row.id, bound)


def _files_uncursor(text: str, sort: str, bound: str) -> tuple[Any, str]:
    if sort != "size":
        return paging.uncursor(text, bound)
    written, _, row_id = paging.unafter(text, bound).partition(":")
    size = bigint(written)  # ASCII digits a `size` column holds, else no cursor of ours
    if size is None or not paging.id_shaped(row_id):
        raise invalid({"cursor": "invalid"})
    return size, row_id


def _list_files(
    slug: str, request: Request, caller: Any, status: str, who: str, sort: str, limit: int
) -> JSONResponse:
    """The files view's list (§8.7.1): `who=mine` the attachments counted to the caller, each
    readable one whole and every other one with its size, uploader and times only;
    `who=all` every attachment of the project the caller may read, and no other. Deleted
    ones are not listed."""
    if request.query_params.get("uploaded_by") is not None:
        raise invalid({"uploaded_by": "extra_forbidden"})  # the pending list's narrowing
    bound = paging.scope(status=status, who=who, sort=sort)
    cursor = request.query_params.get("cursor")
    after = None if cursor is None else _files_uncursor(cursor, sort, bound)
    with engine_of(request).begin() as conn:
        mine = membership(conn, caller, slug)
        mine.require("project:read")
        if who == "all":
            _refuse_all(mine)
        a = t.attachment.c
        query = select(t.attachment).where(a.project_id == mine.project.id, a.deleted_at.is_(None))
        if status == "pending":
            query = query.where(a.message_seq.is_(None))
        elif status == "attached":
            query = query.where(a.message_seq.is_not(None))
        if who == "mine":
            query = query.where(a.uploaded_by.in_(_counted_memberships(mine)))
        shown: list[Any] = []
        readable: set[str] = set()
        # `who=all` drops what the caller may not read, so a page may take more than one read.
        while len(shown) <= limit:
            batch = conn.execute(
                _files_after(query, sort, after).order_by(*_files_order(sort)).limit(limit + 1)
            ).all()
            readable |= attachments.readable_ids(conn, mine, batch)
            for row in batch:
                if row.id not in readable and who == "all":
                    continue
                shown.append(row)
                if len(shown) > limit:
                    break
            if len(batch) <= limit:
                break
            last = batch[-1]
            after = (last.size if sort == "size" else last.uploaded_at, last.id)
        page = shown[:limit]
        next_cursor = _files_cursor(page[-1], sort, bound) if len(shown) > limit else None
        items = attachments.listed(conn, page, readable)
        return JSONResponse({"items": items, "next_cursor": next_cursor})


# --- deleting ------------------------------------------------------------------------------


@router.delete("/projects/{owner}/{slug}/attachments/{attachment_id}")
def delete_attachment(
    slug: str, attachment_id: str, request: Request, caller: AnyCaller
) -> JSONResponse:
    store = blobs.store_of(settings_of(request))

    def action(conn: Connection) -> idempotency.Outcome:
        mine = reader(conn, caller, slug)
        project = lock_project(conn, mine.project.id)
        del project
        row = _row(conn, mine, attachment_id)
        if row.message_seq is not None:
            return _delete_sent(conn, mine, caller, row, store)
        if isinstance(mine, Outsider):
            raise not_found()
        _require_post(mine)
        own = row.uploaded_by == mine.id
        if not own and not _admin_human(mine) and not _owns_uploader(conn, mine, row):
            if mine.kind == "agent" and in_admin_team(mine.trust, mine.role):
                raise humans_only("an agent deletes only what it sent")
            raise not_found()  # another member's pending upload does not exist for it
        # A pending upload leaves no tombstone and no event; the bytes go once the row is.
        conn.execute(delete(t.attachment).where(t.attachment.c.id == row.id))
        on_commit(conn, lambda: store.delete(blobs.key_of(row.project_id, row.id)))
        shown = attachments.view(conn, [row], whole=own)[0]
        return idempotency.Outcome(200, None, None, shown)

    return idempotency.run(engine_of(request), request, caller, action)


def _not_a_participant() -> ApiError:
    return ApiError(
        403, "forbidden", "only a human in the chat deletes here", {"reason": "not_a_participant"}
    )


def _delete_sent(
    conn: Connection, mine: Any, caller: Any, row: Any, store: blobs.BlobStore
) -> idempotency.Outcome:
    """An attachment a message carries (§8.7): readable as the message is, deleted by its
    uploader, by a human in the chat now (a chat message), or by a human with
    `members:admin` (a project message). The row stays as a tombstone, the bytes go after
    the commit, and `attachment_deleted` reaches whoever reads the message. The owner of the
    uploading agent deletes it too, also where they cannot read it (§8.7.1); the answer then
    shows the size, uploader and times only."""
    owner = isinstance(mine, Membership) and _owns_uploader(conn, mine, row)
    can_read = attachments.readable(conn, mine, row)
    if not can_read and not owner:
        raise not_found()  # what the caller cannot read does not exist for it

    def shown(found: Any) -> dict[str, Any]:
        if can_read:
            return attachments.view(conn, [found])[0]
        return attachments.listed(conn, [found], set())[0]

    event = conn.execute(select(t.event).where(t.event.c.seq == row.message_seq)).one()
    if isinstance(mine, Outsider):
        raise ApiError(
            403, "forbidden", "an owner reads along and does not act", {"reason": "observer"}
        )
    if row.deleted_at is not None:  # a deleted one answers with its tombstone (§1.5)
        return idempotency.Outcome(200, None, None, shown(row))
    if row.uploaded_by != mine.id and not owner:
        if mine.kind == "agent":
            raise humans_only("an agent deletes only what it sent")
        if event.conversation_id is None:
            if not mine.may("members:admin"):
                raise forbidden("members:admin")
        elif group_chats.is_group(event.conversation_id):
            if group_chats.access(conn, event.conversation_id, mine) != "participant":
                raise _not_a_participant()
        else:  # a direct chat: its human party
            _, human = chat_parties(conn, mine, event.conversation_id)
            if mine.id != human.id:
                raise _not_a_participant()
    conn.execute(
        update(t.attachment)
        .where(t.attachment.c.id == row.id, t.attachment.c.deleted_at.is_(None))
        .values(deleted_at=clock.now(), deleted_by=mine.principal_id, deleted_reason="deleted")
    )
    on_commit(conn, lambda: store.delete(blobs.key_of(row.project_id, row.id)))
    emit(
        conn,
        mine.project.id,
        "attachment_deleted",
        _audience(conn, event),
        {
            "attachment_id": row.id,
            "message_seq": row.message_seq,
            "reason": "deleted",
            "by": mine.principal_id,
        },
        actor=caller.actor(mine.id),
        subject=("event", str(event.seq)),
        # A chat's notice is the chat's, as the message was: no see-all reaches it.
        conversation_id=event.conversation_id,
    )
    fresh = conn.execute(select(t.attachment).where(t.attachment.c.id == row.id)).one()
    return idempotency.Outcome(200, None, None, shown(fresh))


def _owns_uploader(conn: Connection, mine: Membership, row: Any) -> bool:
    """Whether the caller is the human who owns the agent profile whose membership uploaded
    `row` (§8.7.1): that owner answers for the agent's share and may delete what it uploaded
    in the project, pending or sent."""
    if mine.kind != "human":
        return False
    owner = conn.execute(
        select(t.agent_profile.c.owner_id)
        .join(t.membership, t.membership.c.agent_id == t.agent_profile.c.id)
        .where(t.membership.c.id == row.uploaded_by)
    ).scalar()
    return owner is not None and owner == mine.principal_id


def _audience(conn: Connection, event: Any) -> list[str]:
    """Whoever reads the message, as `event_redacted` reaches it (§8.5): a project message's
    own audience; a direct chat's two parties; a group chat's current participants (their
    observers read along by the owner rule)."""
    if event.conversation_id is None:
        return list(event.audience or [])
    if group_chats.is_group(event.conversation_id):
        return group_chats.audience(group_chats.stays(conn, event.conversation_id))
    return list(event.audience or [])
