"""A member's picture (docs/api.md §6.10).

The picture belongs to the account (`hum-…`) or the agent profile (`agt-…`), never to a
membership, so it is the same in every project. Sources, the first with an image wins:
`uploaded` (the member, or an agent's owner, set it), then `forge` (humans, once the
accounts design links a forge account; nothing writes it yet). A human without either has
`avatar_url` null and the client draws the generated avatar. An agent always has a picture:
after an upload its motif (`motifs`, while the set holds the name it chose), then its
`generated` picture, drawn at the profile's creation (`avatar_generated`).

A picture a public page shows is anyone's to read at an address naming no account (`public`).
Every picture is served in four sizes; the smaller ones are scaled once by the decoder and
kept in `avatar_size` until the picture they were made from changes.

An upload is decoded and encoded again in a process of its own (`avatar_decode`), under
the operator's time and memory budgets, at most `avatar_decodes` at once, of which one
human's calls take at most all but one; the hub stores and serves only the PNG that comes
out. Changes are limited per avatar, whichever credential makes them. Where the kernel refuses
the decoder `no_new_privs`, no image is decoded: uploads are `decoder_unavailable`, and a
smaller size is the stored image as it is (`at_size`).
"""

from __future__ import annotations

import logging
import math
import re
import subprocess
import sys
import threading
from collections.abc import Iterable
from pathlib import Path
from typing import Any, NamedTuple

from sqlalchemy import Connection, Engine, Select, delete, insert, or_, select, update
from sqlalchemy.exc import IntegrityError

from maity_hub import avatar_decode, avatar_generated, clock, image_tools, motifs
from maity_hub import tables as t
from maity_hub.avatar_decode import NO_PRIVS, REFUSED
from maity_hub.chunks import chunks
from maity_hub.config import Settings
from maity_hub.errors import ApiError, decoder_unavailable, invalid, rate_limited
from maity_hub.ratelimit import Limiter
from maity_hub.scopes import OUTSIDE, has_scope

log = logging.getLogger(__name__)

# The first with an image wins: `forge` for a human, `motif` and `generated` for an agent.
SOURCES = ("uploaded", "forge", "motif", "generated")
HEADERS = image_tools.NO_CACHE_HEADERS
# A request whose `v` is the stored image's digest, the one its `avatar_url` carries (§6.10):
# that address only ever names this picture, so the reader's browser keeps it for good.
# `private`: the answer went to a caller `may_read` let through, never to a shared cache.
VERSIONED_HEADERS = {**image_tools.HEADERS, "Cache-Control": "private, max-age=31536000, immutable"}
# A picture a public page shows (§6.10): the URL is versioned, so a browser keeps it a day; a
# shared cache keeps it no longer than a public page (§16.9), so it leaves a proxy within a
# minute once it stops being public.
PUBLIC_HEADERS = {**image_tools.HEADERS, "Cache-Control": "public, max-age=86400, s-maxage=60"}
# The stored image served in place of a smaller size while the decoder is refused (`at_size`),
# at a member's address and at a public one alike: no cache keeps it as that size, a browser
# asks again each time (its `ETag` is the stored image's, so that costs no bytes), and the
# scaled size takes its place once the decoder runs again. `private`: no shared cache stores
# the stand-in at all.
STAND_IN_HEADERS = image_tools.NO_CACHE_HEADERS
STORED_SIDE = 256  # the stored image's side at most (§6.10, Upload)
SIZES = (*avatar_decode.SIZES, STORED_SIDE)  # what `?s=` may ask for
# At most 10 changes an hour for one avatar, whichever credential (or owner) makes them.
CHANGES = Limiter(10, 3600, name="avatars.CHANGES")


class DecodeSlots:
    """The decodes one process runs at once, `count` in all, of which one holder (the human
    behind a call) takes at most all but one, so a single account cannot take every slot
    while others wait. A take that does not fit is refused at once, never queued."""

    def __init__(self, count: int) -> None:
        self.count = count
        self.share = max(1, count - 1)
        self._lock = threading.Lock()
        self._taken = 0
        self._held: dict[str, int] = {}

    def acquire(self, blocking: bool = False, holder: str | None = None) -> bool:
        if blocking:
            raise ValueError("decode slots are never waited for")
        with self._lock:
            if self._taken >= self.count:
                return False
            if holder is not None and self._held.get(holder, 0) >= self.share:
                return False
            self._taken += 1
            if holder is not None:
                self._held[holder] = self._held.get(holder, 0) + 1
            return True

    def release(self, holder: str | None = None) -> None:
        with self._lock:
            if self._taken <= 0:
                raise ValueError("a decode slot released more often than taken")
            self._taken -= 1
            if holder is not None:
                left = self._held[holder] - 1
                if left:
                    self._held[holder] = left
                else:
                    del self._held[holder]


_slots_lock = threading.Lock()
_slots: dict[int, DecodeSlots] = {}


def _slots_for(count: int) -> DecodeSlots:
    with _slots_lock:
        if count not in _slots:
            _slots[count] = DecodeSlots(count)
        return _slots[count]


def holder_of(caller: Any) -> str | None:
    """Whose share of the decode slots a call takes: the human behind it, an agent's owner
    for an agent, so that one person's agents and sessions share one share."""
    found: str | None = None
    if caller.kind == "agent":
        found = caller.owner_id or caller.agent_id
    elif caller.kind == "human":
        found = caller.human_id
    return found


DECODER = Path(avatar_decode.__file__)
REASONS = ("dimensions", "undecodable")  # what the decoder may answer (§6.10)


def decode(
    settings: Settings,
    data: bytes,
    content_type: str,
    mode: str = "avatar",
    *,
    holder: str | None = None,
) -> bytes:
    """The PNG to store (with `mode` `attachment`: the re-encoded image file), or `invalid`
    (`details.fields.body`) for an image that is not accepted, or `rate_limited` when
    every decode slot is taken, or `holder` already holds its share of them (§6.10), or
    `decoder_unavailable` when the kernel refused the decoder `no_new_privs` (§1.3).

    The child runs the decoder file by path under `python -I` with an empty
    environment: neither the hub's settings (the database URL, the forge token) nor its
    `sys.path` reach the process that parses untrusted bytes. It keeps the hub's user,
    so this narrows what an exploited decoder holds; it is not a sandbox. That user could
    read the hub's own `/proc/<pid>/` (its starting environment, its memory) but for the
    hub's process being not dumpable (`process_guard`, Linux); the child asks for
    `no_new_privs` itself (`avatar_decode`) and, refused it, reads no image and exits with
    `NO_PRIVS`: an ERROR here for each such call, and the process's `decoder_refused` is set.
    The exit code alone tells it; what the child wrote decides nothing."""
    seconds = max(1, math.ceil(settings.avatar_decode_seconds))
    slots = _slots_for(settings.avatar_decodes)
    if not slots.acquire(blocking=False, holder=holder):
        raise rate_limited(seconds)
    command = [
        sys.executable,
        "-I",
        str(DECODER),
        content_type,
        str(settings.avatar_decode_memory_mb * 1024 * 1024),
        str(seconds),
        *([mode] if mode != "avatar" else []),
    ]
    try:
        done = subprocess.run(
            command,
            input=data,
            capture_output=True,
            timeout=settings.avatar_decode_seconds,
            check=False,
            env={},
        )
    except subprocess.TimeoutExpired:  # run() has killed it
        log.warning("%s decode killed after %ss", mode, settings.avatar_decode_seconds)
        raise invalid({"body": "undecodable"}, "the image did not decode in time") from None
    finally:
        slots.release(holder)
    if done.returncode == NO_PRIVS:
        raise _refused_decoder(mode, done.stderr)
    detail = _detail(done.stderr)
    if done.returncode == 0 and done.stdout:
        return done.stdout
    if done.returncode == REFUSED:
        reason = done.stdout.decode("ascii", "replace")
        log.info("%s refused: %s (%s)", mode, reason, detail)
        reason = reason if reason in REASONS else "undecodable"
        raise invalid({"body": reason}, "the image was not accepted")
    # Killed by a signal (past its memory or CPU limit, or a crash) or failed otherwise:
    # refused, nothing stored, and the operator can tell it from a plain refusal.
    signal = -done.returncode if done.returncode < 0 else None
    log.warning(
        "%s decoder exited %s%s: %s",
        mode,
        done.returncode,
        f" (signal {signal})" if signal else "",
        detail,
    )
    raise invalid({"body": "undecodable"}, "the image could not be decoded")


# How much of the decoder's stderr is read, and how much of one line is logged.
STDERR_READ = 4096
LINE_LOGGED = 200


def _printable(line: str) -> str:
    """A line of the decoder's stderr as it may go into the log: no control character (a
    carriage return, an escape sequence, a newline) that could forge another line, at most
    `LINE_LOGGED` characters."""
    return "".join(c if c.isprintable() else "?" for c in line[:LINE_LOGGED])


def _detail(stderr: bytes | None) -> str:
    """The last line the decoder wrote, the detail of a refusal or a crash, printable; read
    from the last `STDERR_READ` bytes at most."""
    tail = (stderr or b"")[-STDERR_READ:]
    lines = [text for text in tail.decode("utf-8", "replace").splitlines() if text.strip()]
    return _printable(lines[-1].strip()) if lines else ""


def _first_line(stderr: bytes | None) -> str:
    """The first line the decoder wrote, printable; read from the first `STDERR_READ` bytes."""
    first = (stderr or b"")[:STDERR_READ].partition(b"\n")[0]
    return _printable(first.decode("utf-8", "replace").strip())


# Set once a decoder this process started was refused `no_new_privs`, at the start
# (`check_decoder`) or on a call; it stays set for the life of the process, as the kernel's
# answer does. While it is, a smaller size of a picture is the stored image as it is
# (`at_size`): a public page's pictures start no child and log no error per read.
_refused = threading.Event()


def decoder_refused() -> bool:
    """Whether this process knows the decoder is refused `no_new_privs` (`_refused`)."""
    return _refused.is_set()


def _refused_decoder(mode: str, stderr: bytes | None) -> ApiError:
    """The kernel refused the decoder `no_new_privs`, so it read no image: one ERROR with what
    the decoder said (the errno), the process remembers it, and the call gets
    `decoder_unavailable` (§1.3; hub/context/images.md)."""
    log.error(
        "image decoder refused (%s): %s; no image is decoded until the host allows it",
        mode,
        _first_line(stderr),
    )
    _refused.set()
    return decoder_unavailable()


# The check at the start waits this long for the decoder, in a thread of its own.
CHECK_SECONDS = 15


def check_decoder() -> None:
    """Whether the kernel lets the decoder set `no_new_privs`, asked once as a serving process
    starts (`start_decoder_check`), so that a refusal is in the log right after a deploy, before
    the first upload: the decoder in `check` mode, with no image, which stops right after the
    question. A refusal logs the ERROR and sets `_refused`; a decoder that passes logs nothing.
    Off Linux there is nothing to ask."""
    if sys.platform != "linux":
        return
    command = [sys.executable, "-I", str(DECODER), "image/png", "0", "0", "check"]
    try:
        done = subprocess.run(
            command, input=b"", capture_output=True, timeout=CHECK_SECONDS, check=False, env={}
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        log.warning("the image decoder's check did not finish: %s", type(error).__name__)
        return
    if done.returncode == NO_PRIVS:
        _refused_decoder("check at start", done.stderr)
    elif done.returncode != 0:
        log.warning(
            "the image decoder's check exited %s: %s", done.returncode, _detail(done.stderr)
        )


def start_decoder_check() -> threading.Thread | None:
    """`check_decoder` in a daemon thread, off the start's path: a slow or failing check never
    delays or stops the start. None off Linux."""
    if sys.platform != "linux":
        return None
    thread = threading.Thread(target=check_decoder, name="decoder-check", daemon=True)
    thread.start()
    return thread


def check_rate(owner_id: str) -> None:
    """Refuse before any decoding when this avatar has had its changes for the hour."""
    wait = CHANGES.blocked(owner_id)
    if wait:
        raise rate_limited(wait)


def count_change(conn: Connection | None, owner_id: str) -> None:
    """Count one `PUT` or `DELETE` of this avatar, or refuse it. Inside a transaction
    (`conn`), a rollback or a retry of it gives the count back."""
    wait, mark = CHANGES.place(owner_id)
    if wait:
        raise rate_limited(wait)
    if conn is not None:
        from maity_hub.events import on_rollback

        on_rollback(conn, lambda: CHANGES.release(owner_id, mark))


class Picture(NamedTuple):
    """The picture that applies to one owner: its source and its stored image's `ETag`."""

    owner_id: str
    source: str
    etag: str


def chosen_motifs(conn: Connection, agent_ids: Iterable[str]) -> dict[str, str | None]:
    """`avatar_motif` per agent profile id: the name it chose, or None."""
    ids = {i for i in agent_ids if i and i.startswith("agt-")}
    found: dict[str, str | None] = {}
    for part in chunks(ids):
        for row in conn.execute(
            select(t.agent_profile.c.id, t.agent_profile.c.avatar_motif).where(
                t.agent_profile.c.id.in_(part)
            )
        ):
            found[row.id] = row.avatar_motif
    return found


def _rows(conn: Connection, owner_ids: Iterable[str]) -> dict[str, Picture]:
    """The picture that applies per owner (§6.10, Sources): an upload, then the forge's
    image (a human) or the motif the set still holds (an agent), then the generated one."""
    wanted = {i for i in owner_ids if i}
    if not wanted:
        return {}
    stored: dict[str, dict[str, str]] = {}
    for part in chunks(wanted):
        for row in conn.execute(
            select(t.avatar_image.c.owner_id, t.avatar_image.c.source, t.avatar_image.c.etag).where(
                t.avatar_image.c.owner_id.in_(part)
            )
        ).all():
            stored.setdefault(row.owner_id, {})[row.source] = row.etag
    chosen = chosen_motifs(conn, wanted)
    serving = motifs.current() if any(chosen.values()) else motifs.EMPTY
    found: dict[str, Picture] = {}
    for owner_id in wanted:
        tags = stored.get(owner_id, {})
        motif = serving.named(chosen.get(owner_id))
        if motif is not None:
            tags = {**tags, "motif": motif.etag}
        source = next((s for s in SOURCES if s in tags), None)
        if source is not None:
            found[owner_id] = Picture(owner_id, source, tags[source])
    return found


def url_of(owner_id: str, etag: str) -> str:
    return f"/api/v1/avatars/{owner_id}?v={etag.strip(chr(34))}"


def public_url(etag: str) -> str:
    """The public address of a picture (§6.10): by its digest, naming no account."""
    return f"/api/v1/avatars/public/{etag.strip(chr(34))}"


def urls(conn: Connection, owner_ids: Iterable[str]) -> dict[str, str | None]:
    """`avatar_url` per member id; null where no source has an image."""
    ids = [i for i in owner_ids if i]
    rows = _rows(conn, ids)
    return {i: (url_of(i, rows[i].etag) if i in rows else None) for i in ids}


def public_urls(conn: Connection, owner_ids: Iterable[str]) -> dict[str, str | None]:
    """The public address of each owner's picture, null where none applies. The caller
    decides that the picture is public (`is_public`); this names only the address."""
    ids = [i for i in owner_ids if i]
    rows = _rows(conn, ids)
    return {i: (public_url(rows[i].etag) if i in rows else None) for i in ids}


def _state(owner_id: str, row: Picture | None) -> dict[str, str | None]:
    if row is None:
        return {"avatar_url": None, "avatar_source": None}
    return {"avatar_url": url_of(owner_id, row.etag), "avatar_source": row.source}


def states(conn: Connection, owner_ids: Iterable[str]) -> dict[str, dict[str, str | None]]:
    """`state` of several owners in one query."""
    ids = list(owner_ids)
    rows = _rows(conn, ids)
    return {i: _state(i, rows.get(i)) for i in ids}


def state(conn: Connection, owner_id: str) -> dict[str, str | None]:
    """`{avatar_url, avatar_source}`: the answer of a change, and the settings view."""
    return _state(owner_id, _rows(conn, [owner_id]).get(owner_id))


def stored(conn: Connection, owner_id: str) -> tuple[bytes, str, str] | None:
    """The stored image that applies, its `ETag` and its source."""
    row = _rows(conn, [owner_id]).get(owner_id)
    if row is None:
        return None
    if row.source == "motif":
        motif = motifs.current().with_digest(row.etag.strip('"'))
        if motif is None:  # the set changed under a running process: never
            return None
        return motif.data, motif.etag, "motif"
    data = conn.execute(
        select(t.avatar_image.c.data).where(
            t.avatar_image.c.owner_id == owner_id, t.avatar_image.c.source == row.source
        )
    ).scalar_one()
    return bytes(data), row.etag, row.source


def store_generated(conn: Connection, agent_id: str) -> None:
    """Draw the agent's generated picture and store it (§6.10): at the profile's creation;
    the upgrade that brought it drew it for every profile before."""
    png = avatar_generated.draw(agent_id)
    conn.execute(
        insert(t.avatar_image).values(
            owner_id=agent_id,
            source="generated",
            data=png,
            etag=image_tools.etag(png),
            updated_at=clock.now(),
        )
    )


def kept_size(
    conn: Connection, owner_id: str, source: str, base_etag: str, side: int
) -> tuple[bytes, str] | None:
    """The kept `side` of the stored image whose `ETag` is `base_etag`, if one was made."""
    row = conn.execute(
        select(t.avatar_size.c.data, t.avatar_size.c.etag).where(
            t.avatar_size.c.owner_id == owner_id,
            t.avatar_size.c.source == source,
            t.avatar_size.c.size == side,
            t.avatar_size.c.base_etag == base_etag,
        )
    ).first()
    return None if row is None else (bytes(row.data), row.etag)


def keep_size(
    conn: Connection, owner_id: str, source: str, base_etag: str, side: int, png: bytes
) -> str:
    """Keep a size made from the image whose `ETag` is `base_etag`, while that image is still
    the stored one: a size of a replaced picture is never kept. Two requests that made the
    same size keep one of them. Its `ETag`."""
    tag = image_tools.etag(png)
    still = conn.execute(
        select(t.avatar_image.c.etag).where(
            t.avatar_image.c.owner_id == owner_id, t.avatar_image.c.source == source
        )
    ).scalar()
    if still != base_etag:
        return tag
    key = (
        (t.avatar_size.c.owner_id == owner_id)
        & (t.avatar_size.c.source == source)
        & (t.avatar_size.c.size == side)
    )
    conn.execute(delete(t.avatar_size).where(key & (t.avatar_size.c.base_etag != base_etag)))
    try:
        with conn.begin_nested():
            conn.execute(
                insert(t.avatar_size).values(
                    owner_id=owner_id,
                    source=source,
                    size=side,
                    base_etag=base_etag,
                    data=png,
                    etag=tag,
                )
            )
    except IntegrityError:  # the other request kept it first: the same bytes
        pass
    return tag


def side_of(png: bytes) -> int:
    """The stored image's side, from its PNG header (it is square)."""
    return avatar_decode.dimensions(png, "image/png")[0]


def is_public(conn: Connection, hub: Settings, owner_id: str) -> bool:
    """§6.10, A public picture: a human's while the hub serves their page and their
    `public_profile` is on; an agent's while its owner's served page lists it, which
    every agent with a page of its own is (§16.9). An organisation's never."""
    from maity_hub import public_people

    if not hub.public_pages:
        return False
    if owner_id.startswith("hum-"):
        human = conn.execute(select(t.human).where(t.human.c.id == owner_id)).first()
        return (
            human is not None and bool(human.public_profile) and public_people.served(conn, human)
        )
    if owner_id.startswith("agt-"):
        agent = conn.execute(
            select(t.agent_profile.c.owner_id).where(
                t.agent_profile.c.id == owner_id, t.agent_profile.c.deleted_at.is_(None)
            )
        ).first()
        if agent is None:
            return False
        owner = conn.execute(select(t.human).where(t.human.c.id == agent.owner_id)).first()
        return owner is not None and any(
            listed.agent.id == owner_id for listed in public_people.listed_agents(conn, owner)
        )
    return False


DIGEST = re.compile(r"[0-9a-f]{16,64}")


def public(conn: Connection, hub: Settings, digest: str) -> tuple[bytes, str, str, str] | None:
    """`GET /avatars/public/{digest}` (§6.10): the stored image whose digest this is, while a
    picture with it is public, with its `ETag`, owner (`""` for a motif) and source. A
    motif's digest answers at every time; two owners with the same bytes share the digest,
    and it answers while either is public."""
    if not DIGEST.fullmatch(digest):
        return None
    motif = motifs.current().with_digest(digest)
    if motif is not None:
        return motif.data, motif.etag, "", "motif"
    tag = f'"{digest}"'
    owners = conn.execute(
        select(t.avatar_image.c.owner_id).where(t.avatar_image.c.etag == tag).distinct()
    ).scalars()
    for owner_id in sorted(owners):
        row = _rows(conn, [owner_id]).get(owner_id)
        if row is not None and row.etag == tag and is_public(conn, hub, owner_id):
            found = stored(conn, owner_id)
            if found is not None:
                return found[0], found[1], owner_id, found[2]
    return None


def at_size(
    engine: Engine,
    settings: Settings,
    owner_id: str,
    found: tuple[bytes, str, str],
    side: int,
) -> tuple[bytes, str, bool]:
    """The picture `found` (bytes, `ETag`, source) at `side` pixels (§6.10, Sizes): the
    stored image at 256 and for a picture no larger than `side`; a motif's sizes from the set;
    any other size scaled once by the decoder, outside a transaction, and kept, then served
    from what was kept. The third value is False when the answer stands in for the size: the
    decoder is refused (`decoder_refused`, or this call finds it so), and the stored image is
    served as it is, nothing kept, so the caller marks it not to be kept as that size."""
    data, etag, source = found
    if side >= STORED_SIDE or side_of(data) <= side:
        return data, etag, True
    if source == "motif":
        motif = motifs.current().with_digest(etag.strip('"'))
        return (*motif.at(side), True) if motif is not None else (data, etag, True)
    with engine.begin() as conn:
        kept = kept_size(conn, owner_id, source, etag, side)
    if kept is not None:
        return (*kept, True)
    if decoder_refused():  # no child, no error per read: the start or a call logged it
        return data, etag, False
    try:
        png = decode(settings, data, "image/png", mode=f"size{side}")
    except ApiError as error:
        if error.code != "decoder_unavailable":
            raise
        return data, etag, False
    with engine.begin() as conn:
        return png, keep_size(conn, owner_id, source, etag, side, png), True


def lock_owner(conn: Connection, owner_id: str) -> None:
    """Serialise changes of one picture: two uploads must not both find no row and
    both insert one. An organisation's is the row its deletion locks too (§6.26), so a picture
    is not stored after the deletion removed the old one."""
    table = (
        t.org
        if owner_id.startswith("org-")
        else t.agent_profile if owner_id.startswith("agt-") else t.human
    )
    conn.execute(select(table.c.id).where(table.c.id == owner_id).with_for_update()).first()


def drop_sizes(conn: Connection, owner_id: str, source: str | None = None) -> None:
    """The kept sizes go with the image they were made from (§6.10, Sizes); with no
    `source`, those of every source."""
    where = t.avatar_size.c.owner_id == owner_id
    if source is not None:
        where = where & (t.avatar_size.c.source == source)
    conn.execute(delete(t.avatar_size).where(where))


def remove_all(conn: Connection, owner_id: str) -> None:
    """Every stored image of the owner, whatever its source, and every size kept of them:
    for a deleted account (§2.9)."""
    conn.execute(delete(t.avatar_image).where(t.avatar_image.c.owner_id == owner_id))
    drop_sizes(conn, owner_id)


def store_upload(conn: Connection, owner_id: str, png: bytes) -> None:
    drop_sizes(conn, owner_id, "uploaded")
    values = {"data": png, "etag": image_tools.etag(png), "updated_at": clock.now()}
    key = (t.avatar_image.c.owner_id == owner_id) & (t.avatar_image.c.source == "uploaded")
    if conn.execute(update(t.avatar_image).where(key).values(**values)).rowcount == 0:
        conn.execute(insert(t.avatar_image).values(owner_id=owner_id, source="uploaded", **values))


def remove_upload(conn: Connection, owner_id: str) -> None:
    drop_sizes(conn, owner_id, "uploaded")
    conn.execute(
        delete(t.avatar_image).where(
            t.avatar_image.c.owner_id == owner_id, t.avatar_image.c.source == "uploaded"
        )
    )


def choose_motif(conn: Connection, agent_id: str, name: Any, caller: Any) -> None:
    """`avatar_motif` in `PATCH /me` (the agent) or `PATCH /agents/{id}` (its owner): a name
    of the set, or None to clear it (§6.10). A name the set does not hold is `invalid`; a
    choice counts as a change under the per-avatar limit, a repeat of the current one too.
    It shows while no upload does, and `avatar_changed` follows only when it shows."""
    from maity_hub import moderation

    if name is not None and (not isinstance(name, str) or motifs.current().named(name) is None):
        raise invalid({"avatar_motif": "unknown"}, "the hub ships no motif of that name")
    # The lock first: a reset holds it until its hold is written, so the check reads that hold.
    lock_owner(conn, agent_id)
    if name is not None:  # a motif restores a reset picture: not while its hold stands (§16.8)
        moderation.refuse_held(conn, "profile", agent_id, "remove")
    count_change(conn, agent_id)  # given back if this transaction rolls back
    before = state(conn, agent_id)
    conn.execute(
        update(t.agent_profile).where(t.agent_profile.c.id == agent_id).values(avatar_motif=name)
    )
    announce(conn, agent_id, before, caller)


def clear_motif(conn: Connection, agent_id: str) -> None:
    """The agent's chosen motif dropped by a moderation reset (§16.8). A deleted profile
    clears it in its own update (routes/agents.py), not here."""
    conn.execute(
        update(t.agent_profile).where(t.agent_profile.c.id == agent_id).values(avatar_motif=None)
    )


def announce(conn: Connection, owner_id: str, before: dict[str, str | None], caller: Any) -> None:
    """`avatar_changed` in every project the member is in, when the effective picture's
    source or content changed (§6.10, §8.2). The member is the actor where it made the
    change itself; an owner's change has none, so the event does not name the owner."""
    from maity_hub.events import Actor, emit

    after = state(conn, owner_id)
    if after == before:  # the same bytes give the same URL: nothing changed
        return
    _touch_page(conn, owner_id)
    memberships = conn.execute(
        _active_memberships(owner_id, t.membership.c.id, t.membership.c.project_id)
    ).all()
    # A moderation reset passes its actor (`{kind: moderation, report_id}`, §8.2) as is.
    from_moderation = isinstance(caller, Actor)
    own = not from_moderation and caller.principal_id == owner_id
    for membership in sorted(memberships, key=lambda m: m.project_id):
        emit(
            conn,
            membership.project_id,
            "avatar_changed",
            ["all"],
            {"member_id": owner_id, "avatar_url": after["avatar_url"]},
            actor=caller if from_moderation else (caller.actor(membership.id) if own else None),
            subject=("member", owner_id),
        )


def _touch_page(conn: Connection, owner_id: str) -> None:
    """The picture is an input of the pages that show it (§16.9): the person's page and the
    pages of their agents (each names its owner with the picture), or the agent's page and its
    owner's page; and the page of each public project with the member in its team and
    `online`, with its Team and Organisation tabs (`public_projects.pages_with_picture`). Rendered
    again at once, so a stored page names the current public address and never the old one,
    which answers `not_found` from now on."""
    from maity_hub import public_agents, public_pages, public_people, public_projects

    if owner_id.startswith("hum-"):
        public_pages.touch(
            conn,
            public_people.KIND,
            owner_id,
            others=lambda: [
                *public_projects.pages_with_picture(conn, owner_id),
                *public_agents.pages_of_owner(conn, owner_id),
            ],
        )
    elif owner_id.startswith("agt-"):
        public_pages.touch(
            conn,
            public_agents.KIND,
            owner_id,
            others=lambda: public_projects.pages_with_picture(conn, owner_id),
        )
        public_people.touch_owner_of(conn, owner_id)


def may_read(conn: Connection, caller: Any, owner_id: str) -> bool:
    """§6.10, who may read the image of `owner_id`: `readable` for that one id, so the image
    route and every list decide by one rule (hub/context/images.md bfafc5c9)."""
    return owner_id in readable(conn, caller, [owner_id])


def readable(conn: Connection, caller: Any, owner_ids: Iterable[str]) -> set[str]:
    """§6.10, which of these images the caller may read: the member itself, the agent's owner,
    a caller sharing a project with it, a `members:admin` of a project where an agent the
    human owns is a member, and the instance admin for a human's picture; an organisation's
    picture its members and the members of its projects, nobody else.

    The set form of the rule, for a page at once: each branch reads all of its ids in one
    statement for every `chunks.CHUNK` ids, whatever their number. A branch that compares the
    caller's memberships with the target's (a shared project, an admin of the agent's project,
    an agent caller) reads both in one statement (a join) and decides on the rows it returned:
    the two memberships come from one statement's snapshot, never from reads at two moments.
    Nothing holds after that statement: a membership that ends later, before the page is sent,
    is not seen by this answer, as it was not when the rule was asked one id at a time (then
    the caller's and the target's memberships were read in two statements even for one id).
    The image itself is decided again when it is fetched (`GET /avatars/{id}`). The agents'
    owners come from `agent_owners.owners_of`, the one batch read of an agent's owner by id."""
    wanted = {i for i in owner_ids if i}
    if not wanted:
        return set()
    if caller.kind == "agent":
        return _agent_reads(conn, caller, wanted)
    if caller.kind != "human":
        return set()
    me = caller.human_id
    found = {i for i in wanted if i == me}
    orgs = {i for i in wanted - found if i.startswith("org-")}
    # An organisation's picture: its members and the members of its projects, nobody else.
    found |= _reads_orgs(conn, me, orgs)
    rest = wanted - found - orgs
    agents = {i for i in rest if i.startswith("agt-")}
    if agents:
        # member_views -> avatars -> agent_owners -> member_views
        from maity_hub import agent_owners

        owners = agent_owners.owners_of(conn, agents)
        found |= {a for a in agents if owners.get(a) == me}
    rest -= found
    # The instance admin reads every human's picture (any id but an agent's or an
    # organisation's, as the rule asked it one id at a time).
    others = {i for i in rest if not i.startswith("agt-")}
    if others:
        from maity_hub.admin import is_instance_admin

        if is_instance_admin(conn, me):
            found |= others
            rest -= others
    if rest:
        found |= _shares_a_project(conn, me, rest)
    rest -= found
    # The owner of an agent is shown to admins only (§6.2), and so is their picture.
    found |= _admin_of_their_agents(conn, me, {i for i in rest if i.startswith("hum-")})
    return found


def _target(row: Any) -> str:
    return str(row.agent_id or row.human_id)


def _shares_a_project(conn: Connection, me: str, ids: set[str]) -> set[str]:
    """Of these members, those with an active membership in a project where the human holds
    one too: both memberships read in one statement."""
    mine, theirs = t.membership.alias("mine"), t.membership.alias("theirs")
    found: set[str] = set()
    for part in chunks(ids):
        rows = conn.execute(
            select(theirs.c.human_id, theirs.c.agent_id)
            .select_from(theirs.join(mine, mine.c.project_id == theirs.c.project_id))
            .where(
                mine.c.human_id == me,
                mine.c.active.is_(True),
                theirs.c.active.is_(True),
                _member_column_of(theirs, part),
            )
            .distinct()
        )
        found |= {_target(row) for row in rows} & set(part)
    return found


def _member_column_of(table: Any, ids: list[str]) -> Any:
    """The memberships in `table` of these members: an agent profile's by its id, any other's
    by the human's, as the rule asked it one id at a time."""
    agents = [i for i in ids if i.startswith("agt-")]
    humans = [i for i in ids if not i.startswith("agt-")]
    clauses = []
    if agents:
        clauses.append(table.c.agent_id.in_(agents))
    if humans:
        clauses.append(table.c.human_id.in_(humans))
    return or_(*clauses)


def _admin_of_their_agents(conn: Connection, me: str, humans: set[str]) -> set[str]:
    """Of these humans, those who own an agent with an active membership in a project where
    the caller holds `members:admin`: the caller's membership, the agent's and its profile
    read in one statement, the scope decided on the caller's row as that statement read it."""
    if not humans:
        return set()
    mine, theirs, profile = (
        t.membership.alias("mine"),
        t.membership.alias("theirs"),
        t.agent_profile,
    )
    found: set[str] = set()
    for part in chunks(humans):
        rows = conn.execute(
            select(profile.c.owner_id, mine.c.trust, mine.c.role_base)
            .select_from(
                theirs.join(profile, profile.c.id == theirs.c.agent_id).join(
                    mine, mine.c.project_id == theirs.c.project_id
                )
            )
            .where(
                profile.c.owner_id.in_(part),
                theirs.c.active.is_(True),
                mine.c.human_id == me,
                mine.c.active.is_(True),
            )
            .distinct()
        )
        found |= {
            row.owner_id
            for row in rows
            if has_scope(row.trust, row.role_base, "human", "members:admin")
        }
    return found


def _reads_orgs(conn: Connection, me: str, orgs: set[str]) -> set[str]:
    """Of these organisations, those the human is a member of, or of a project one owns."""
    if not orgs:
        return set()
    m, p, om = t.membership.c, t.project.c, t.org_member.c
    found: set[str] = set()
    for part in chunks(orgs):
        found |= set(
            conn.execute(select(om.org_id).where(om.org_id.in_(part), om.human_id == me)).scalars()
        )
        left = [o for o in part if o not in found]
        if left:
            found |= set(
                conn.execute(
                    select(p.owner_org_id)
                    .select_from(t.membership.join(t.project, p.id == m.project_id))
                    .where(p.owner_org_id.in_(left), m.human_id == me, m.active.is_(True))
                    .distinct()
                ).scalars()
            )
    return found


def _agent_reads(conn: Connection, caller: Any, ids: set[str]) -> set[str]:
    """An agent reads its own picture and those of the members it shares a project with: on a
    project route the one it acts in, else any of its live attachments that is not isolated
    (§6.17), never a project its profile is in without this instance, nor one where it is an
    outsider. Its memberships and the targets' are read in one statement."""
    from maity_hub import attached

    found = {i for i in ids if i == caller.agent_id}
    rest = ids - found
    if not rest:
        return found
    if caller.membership_id is not None:
        memberships = select(t.membership.c.id).where(t.membership.c.id == caller.membership_id)
    else:
        memberships = attached.free_memberships(caller)
    mine, theirs = t.membership.alias("mine"), t.membership.alias("theirs")
    for part in chunks(rest):
        rows = conn.execute(
            select(theirs.c.human_id, theirs.c.agent_id)
            .select_from(theirs.join(mine, mine.c.project_id == theirs.c.project_id))
            .where(
                mine.c.id.in_(memberships),
                mine.c.trust != OUTSIDE,
                theirs.c.active.is_(True),
                _member_column_of(theirs, part),
            )
            .distinct()
        )
        found |= {_target(row) for row in rows} & set(part)
    return found


def public_ids(conn: Connection, hub: Settings, owner_ids: Iterable[str]) -> set[str]:
    """`is_public` for several owners: the people in one read of their rows and one of their
    holds for every `chunks.CHUNK` ids; an agent one at a time, by its owner's listed agents;
    an organisation never."""
    from maity_hub import public_people

    wanted = {i for i in owner_ids if i}
    if not hub.public_pages or not wanted:
        return set()
    people: list[Any] = []
    for part in chunks(i for i in wanted if i.startswith("hum-")):
        people += conn.execute(select(t.human).where(t.human.c.id.in_(part))).all()
    found = set(public_people.served_of(conn, [h for h in people if h.public_profile]))
    found |= {i for i in wanted if i.startswith("agt-") and is_public(conn, hub, i)}
    return found


def shown(conn: Connection, hub: Settings, caller: Any, owner_ids: Iterable[str]) -> dict[str, Any]:
    """`avatar_url` per owner for a page (§6.10): the image's address where the caller may
    read it (null when no picture applies, never the public address then); else, for a public
    picture, its public address, which names no account; else null. One `urls` and one
    `public_urls` read for the whole page."""
    ids = [i for i in dict.fromkeys(owner_ids) if i]
    read = readable(conn, caller, ids)
    own = urls(conn, [i for i in ids if i in read]) if read else {}
    public = public_ids(conn, hub, [i for i in ids if i not in read])
    shared = public_urls(conn, [i for i in ids if i in public]) if public else {}
    return {i: own.get(i) if i in read else shared.get(i) for i in ids}


def _active_memberships(member_id: str, *columns: Any) -> Select[Any]:
    """`columns` of the member's active memberships: an agent profile's or a human's."""
    column = t.membership.c.agent_id if member_id.startswith("agt-") else t.membership.c.human_id
    return select(*columns).where(column == member_id, t.membership.c.active.is_(True))


class Reencoded(NamedTuple):
    """An attachment's image as the hub stores it (docs/api.md §8.7): the bytes, their
    type, and the size the stored file's own header states."""

    data: bytes
    type: str
    width: int
    height: int


def decode_attachment(
    settings: Settings, data: bytes, content_type: str, *, holder: str | None = None
) -> Reencoded:
    """An attachment's image decoded and encoded again, in the avatar decoder's process,
    under its budgets and its decode slots (§8.7); `invalid` (`details.fields.body`) for
    an image that is not accepted, `rate_limited` when every slot is taken or `holder`
    holds its share."""
    stored = decode(settings, data, content_type, "attachment", holder=holder)
    kind = image_tools.STORED[content_type].type
    try:
        width, height = avatar_decode.dimensions(stored, kind)
    except avatar_decode.Refused:
        raise invalid({"body": "undecodable"}, "the image could not be decoded") from None
    return Reencoded(stored, kind, width, height)
