"""Positions in a human's notifications (docs/api.md §18.2): opaque, sealed, bound to the
human they were issued to.

A position is a vector: per project the human is a member of, the highest `seq` it
covers, and for the account the highest record number. It is sealed with AES-256-GCM
(`secretbox.seal`) under the position key, with the human's id and the purpose as
associated data and a version inside, and written as base64url without padding. The key
comes from `MAITY_SECRET_KEY` (HKDF) when it is set, else from a random key the hub stores
at first use; changing the instance key invalidates every position. A vector whose inline
form would pass the cap is stored, and the position is a sealed handle to it, kept 30 days
after its last use (`retention`).

The bell reads in a transaction that only reads (`db.read_snapshot`), so there `issue` and
`read` leave their two writes, a stored vector and the last use of a handle read, to `Later`,
which runs them in a short write transaction after it (hub/context/notifications.md).
"""

from __future__ import annotations

import binascii
import json
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Connection, Engine, insert, select, update

from maity_hub import b64url, clock, ids, secretbox
from maity_hub import instance_settings as store
from maity_hub import tables as t

PURPOSE = "notifications.position"
VERSION = 1
MAX_LENGTH = 4096
# The hub's own position key when no instance key is set; not an admin secret, and not
# sealed (there is no key to seal it with): whoever reads the database reads every
# notification anyway (§18.2).
KEY_NAME = "notifications.position_key"

store.register_secret(KEY_NAME)


@dataclass(frozen=True)
class Position:
    projects: dict[str, int] = field(default_factory=dict)  # project id → highest seq
    account: int = 0  # highest record number

    def covers_event(self, project_id: str, seq: int, start: int) -> bool:
        """Whether an event lies behind the position; a project without a component
        starts where the membership began (§18.2)."""
        return seq <= max(self.projects.get(project_id, start), start)

    def covers_record(self, n: int) -> bool:
        return n <= self.account


class Gone(Exception):
    """A handle the snapshot read was deleted by `retention` before its last use was written:
    the position does not open any more, as if the snapshot had not found it (§18.2)."""


@dataclass
class Later:
    """The position writes of a transaction that only reads: the vectors `issue` stored as
    handles and the handles `read` opened, written by `apply` or `write` once that transaction
    ended. The handle's id is in the position already, so the position issued is the same."""

    stored: list[dict[str, Any]] = field(default_factory=list)
    used: list[str] = field(default_factory=list)

    def apply(self, engine: Engine) -> None:
        """`write` in a transaction of its own; nothing to write, no transaction."""
        if not self.stored and not self.used:
            return
        with engine.begin() as conn:
            self.write(conn)

    def write(self, conn: Connection) -> None:
        """Write them on `conn`, the last uses first: `Gone` when a handle opened in the snapshot
        is no longer stored, which the hourly sweep may delete in between, so the caller's
        transaction rolls back with nothing written. Each handle is touched once, however often
        the snapshot opened it."""
        for handle in dict.fromkeys(self.used):
            if _touch(conn, handle) == 0:
                raise Gone(handle)
        for row in self.stored:
            conn.execute(insert(t.notification_position).values(**row))


def _touch(conn: Connection, handle: str) -> int:
    """The handle's last use, from which `retention` keeps it 30 days: how many rows it
    matched, 1 or 0 (MySQL and MariaDB count matched rows too: SQLAlchemy connects with
    `FOUND_ROWS`)."""
    return conn.execute(
        update(t.notification_position)
        .where(t.notification_position.c.id == handle)
        .values(last_used_at=clock.now())
    ).rowcount


def prepare(engine: Engine, secret_key: bytes | None) -> None:
    """Make the stored position key at first use, in a transaction of its own; once an
    instance key is set it is no longer used and is removed."""
    secretbox.prepare_fallback(engine, secret_key, KEY_NAME)


def _key(conn: Connection, secret_key: bytes | None) -> bytes:
    key = secretbox.purpose_key(conn, secret_key, PURPOSE, KEY_NAME)
    if key is None:
        raise RuntimeError("the position key is not prepared")
    return key


def _field(human_id: str) -> str:
    """The associated data of a position: the human's id and the purpose. `secretbox`
    seals the field as its UTF-8 bytes, the bytes every position was issued with."""
    return f"{human_id}|{PURPOSE}"


def _seal(key: bytes, human_id: str, body: dict[str, Any]) -> str:
    return b64url.encode(secretbox.seal(key, _field(human_id), json.dumps(body).encode()))


def _open(key: bytes, human_id: str, token: str) -> dict[str, Any] | None:
    try:
        plain = secretbox.open_sealed(key, _field(human_id), b64url.decode(token))
        body = json.loads(plain)
    except (binascii.Error, ValueError, secretbox.SealedError):
        return None
    return body if isinstance(body, dict) and body.get("v") == VERSION else None


def issue(
    conn: Connection,
    secret_key: bytes | None,
    human_id: str,
    position: Position,
    later: Later | None = None,
) -> str:
    """The sealed position. A vector past the cap is stored and the position names its
    handle: the row is written on `conn`, or by `later` when it is given."""
    key = _key(conn, secret_key)
    vector = {"p": position.projects, "a": position.account}
    inline = _seal(key, human_id, {"v": VERSION, **vector})
    if len(inline) <= MAX_LENGTH:
        return inline
    handle = ids.new_id("notification_position")
    now = clock.now()
    row = {
        "id": handle,
        "human_id": human_id,
        "vector": vector,
        "created_at": now,
        "last_used_at": now,
    }
    if later is None:
        conn.execute(insert(t.notification_position).values(**row))
    else:
        later.stored.append(row)
    return _seal(key, human_id, {"v": VERSION, "h": handle})


def read(
    conn: Connection,
    secret_key: bytes | None,
    human_id: str,
    token: str,
    later: Later | None = None,
) -> Position | None:
    """The position, or None for one that does not open for this human: forged,
    altered, another human's, an old key, an old version, an expired handle, or the
    two-part form issued before (§18.2). A handle opened is used: its last use is written on
    `conn`, or by `later` when it is given."""
    if not token or len(token) > MAX_LENGTH:
        return None
    body = _open(_key(conn, secret_key), human_id, token)
    old = secretbox.previous()
    if body is None and old is not None and secret_key is not None:
        # During a rotation a position issued under the old key still opens; it is not
        # stored, so nothing reseals it, and it stops opening once the old key is removed
        # (hub/context/secrets.md).
        body = _open(secretbox.derive(old, PURPOSE), human_id, token)
    if body is None:
        return None
    if "h" in body:
        row = conn.execute(
            select(t.notification_position).where(
                t.notification_position.c.id == str(body["h"]),
                t.notification_position.c.human_id == human_id,
            )
        ).first()
        if row is None:
            return None
        if later is None:
            _touch(conn, row.id)
        else:
            later.used.append(row.id)
        body = {"v": VERSION, **row.vector}
    projects, account = body.get("p"), body.get("a")
    if not isinstance(projects, dict) or not isinstance(account, int):
        return None
    if not all(isinstance(k, str) and isinstance(v, int) for k, v in projects.items()):
        return None
    return Position(dict(projects), account)
