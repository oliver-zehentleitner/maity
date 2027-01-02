"""`maity-hub rekey`: rotate the instance key (docs/api.md §16.2, hub/context/secrets.md).

The operator sets the new key as `MAITY_SECRET_KEY` and the one it replaces as
`MAITY_SECRET_KEY_OLD`, rolls the pods out, and runs this once in a hub pod. While both are
set the hub reads with either key and writes with the new one (`secretbox.open_either`), so
the rollout and this run need no downtime. What each kind of value gets:

- Sealed with the instance key, resealed with the new one: the verifiers of agent and
  runner credentials (`s1:` rows; plain ones are left as they are), second-factor secrets
  and pending ones, human forge tokens, GitLab project tokens, forge write credentials, forge
  webhook secrets, the keys and endpoints of decision models (their row's `key_id` set to
  the new key's id as each is resealed), the SMTP password stored in the database. A value
  the new key opens already is skipped, so a second run reseals nothing.
- Keyed with it, not recomputable because the input is not stored:
  - known sources' fingerprints: deleted where not under the new key (`key_id`); a sign-in
    during the rotation rewrites a known one under the new key, the rest count as new
    sources at their next sign-in;
  - recovery codes: counted, never resealed. A code made under the old key works until the
    old key is removed, then answers as a wrong code; its human makes new codes first. The
    rotation's start, or this run if no pod with both keys started yet, tells each such
    human once, in the web and by mail (`second_factor.tell_rotation`). Codes under a key
    an earlier rotation removed are counted apart: they no longer work, whatever this run
    keeps;
  - address and registration locks: rows that only serialise, made again at their next use.
    Every row that is not the new key's row of a stored address is deleted, so nothing under
    a retired key is left to confirm a guessed address. They are taken under both keys while
    both are set, so a run after the old key is removed deletes the last ones.
- Neither stored nor recomputed: notification positions (they open under either key until
  the old key goes), counts keyed by an address (they start fresh), the read limit's log
  tags. The mail signing key (`MAITY_MAIL_SIGNING_KEY`) is a key of its own: mail links and
  codes are untouched.

Before writing anything every sealed value is opened. One that opens with neither key (a
wrong old key, an altered row) refuses the run, and nothing is written; the refusal names
the kind and the count, never a value. Both passes, that check and the reseal, read each kind
`PAGE` rows at a time and keep only counts between pages, so the run's memory does not grow
with the number of credentials. Each page is resealed in a short transaction of its own,
writing a row only while it still holds the value read, so the run can be stopped and run
again, and a value changed meanwhile keeps its change. Without `MAITY_SECRET_KEY_OLD` the run
reseals nothing: it checks that the new key opens everything and deletes what is not under
it. Nothing prints a key, a sealed value or an address; `secretbox.key_id` names the keys.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Connection, Engine, and_, delete, func, or_, select, update

from maity_hub import (
    decision_model_store,
    forge_credentials,
    forge_project_tokens,
    forge_tokens,
    forge_webhook,
    secretbox,
)
from maity_hub import tables as t
from maity_hub.auth import second_factor, verifiers
from maity_hub.mail import address as addresses
from maity_hub.mail import settings as mail_settings
from maity_hub.registration_accounts import BUDGET_LOCK

BATCH = 500
# Rows read at a time, in each pass over a sealed kind: the run holds one page, with its
# plaintexts, never the whole table (hub/context/secrets.md).
PAGE = BATCH
NEW, OLD, NEITHER = "new", "old", "neither"


@dataclass(frozen=True)
class _Sealed:
    """One kind of sealed value: where it is, the associated data it is sealed under, and
    how the column holds the sealed bytes."""

    name: str
    table: Any
    column: str
    keys: tuple[str, ...]  # the row's primary key
    field: Callable[[Any], str]
    where: Any = None  # the rows of the kind, when not every row of the table
    decode: Callable[[Any], bytes | None] = lambda value: value  # None: not sealed, skipped
    encode: Callable[[bytes], Any] = lambda sealed: sealed
    # A column of the row naming the key its sealed values are under (`secretbox.key_id`),
    # set to the new key's id in the update that reseals: a decision model's row.
    key_id: str | None = None


def _verifier_decode(value: str) -> bytes | None:
    if not value.startswith(verifiers.SEALED):
        return None  # plain: `seal-verifiers` seals it, rekey has nothing to do
    try:
        return base64.b64decode(value[len(verifiers.SEALED) :], validate=True)
    except (binascii.Error, ValueError):
        return b""  # opens with neither key: refused like any value that does not open


def _verifier_encode(sealed: bytes) -> str:
    return verifiers.SEALED + base64.b64encode(sealed).decode("ascii")


def _text_decode(value: str) -> bytes | None:
    try:
        return base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        return b""


SEALED_KINDS: tuple[_Sealed, ...] = (
    _Sealed(
        "credential verifiers",
        t.credential,
        "verifier",
        ("id",),
        lambda row: verifiers.field("credential", row.id),
        decode=_verifier_decode,
        encode=_verifier_encode,
    ),
    _Sealed(
        "runner credential verifiers",
        t.runner_credential,
        "verifier",
        ("id",),
        lambda row: verifiers.field("runner_credential", row.id),
        decode=_verifier_decode,
        encode=_verifier_encode,
    ),
    _Sealed(
        "second-factor secrets",
        t.second_factor,
        "secret",
        ("human_id",),
        lambda row: second_factor.SECRET_FIELD,
        where=t.second_factor.c.secret.is_not(None),
    ),
    _Sealed(
        "pending second-factor secrets",
        t.second_factor,
        "pending_secret",
        ("human_id",),
        lambda row: second_factor.SECRET_FIELD,
        where=t.second_factor.c.pending_secret.is_not(None),
    ),
    _Sealed(
        "forge tokens",
        t.forge_token,
        "token_sealed",
        ("human_id",),
        lambda row: forge_tokens._field(row.human_id),
    ),
    _Sealed(
        "GitLab project tokens",
        t.forge_project_token,
        "token_sealed",
        ("project_id",),
        lambda row: forge_project_tokens.field(row.project_id),
    ),
    _Sealed(
        "forge write credentials",
        t.forge_credential,
        "token_sealed",
        ("id",),
        lambda row: forge_credentials.field(row.id),
    ),
    _Sealed(
        "forge webhook secrets",
        t.forge_webhook,
        "secret_sealed",
        ("project_id",),
        lambda row: forge_webhook.field(row.project_id),
    ),
    _Sealed(
        "decision model keys",
        t.decision_model,
        decision_model_store.KEY,
        ("human_id",),
        lambda row: decision_model_store.field(decision_model_store.KEY, row.human_id),
        where=t.decision_model.c.key_sealed.is_not(None),
        key_id="key_id",
    ),
    _Sealed(
        "decision model endpoints",
        t.decision_model,
        decision_model_store.ENDPOINT,
        ("human_id",),
        lambda row: decision_model_store.field(decision_model_store.ENDPOINT, row.human_id),
        where=t.decision_model.c.endpoint_sealed.is_not(None),
        key_id="key_id",
    ),
    _Sealed(
        "stored SMTP password",
        t.instance_secret,
        "sealed",
        ("name",),
        lambda row: mail_settings.PASSWORD_SECRET,
        where=t.instance_secret.c.name == mail_settings.PASSWORD_SECRET,
        decode=_text_decode,
        encode=lambda sealed: base64.b64encode(sealed).decode(),
    ),
)
# The pages walk a one-column key (`_pages`); a kind with a wider key needs a row comparison.
assert all(len(kind.keys) == 1 for kind in SEALED_KINDS)


@dataclass
class Count:
    """One kind's line. Sealed kinds: `done` resealed, `already` under the new key, `old`
    still under the old key, `neither` opened by neither. Keyed kinds: `done` deleted,
    `already` kept, `old` still under another key. In a dry run `done` is what a run would
    write, and nothing is."""

    done: int = 0
    already: int = 0
    old: int = 0
    neither: int = 0


@dataclass
class Report:
    new_key_id: str
    old_key_id: str | None
    sealed: dict[str, Count] = field(default_factory=dict)
    deleted: dict[str, Count] = field(default_factory=dict)
    # Enrolled humans with unused recovery codes that stop working when the old key goes:
    # under it, or from before key ids (`second_factor.tell_rotation` labels them with it).
    recovery_humans: int = 0
    told: int = 0  # of them, told by this run (`second_factor.tell_rotation`); 0 if told before
    # Of them, not told about this rotation yet: after a real run 0; a dry run tells nobody.
    untold: int = 0
    # Enrolled humans with unused recovery codes under neither key: a key an earlier rotation
    # removed. Those codes no longer work; keeping the old key does not change that.
    recovery_dead: int = 0
    refused: bool = False  # a value opened with neither key: nothing written
    ids_collide: bool = False  # the two keys share a key id: nothing read or written

    @property
    def left(self) -> int:
        """`left with old key`: sealed values and fingerprints not under the new key. The
        lock rows are not in it: they are taken under both keys while both are set."""
        sources = self.deleted.get("known sources")
        return sum(c.old for c in self.sealed.values()) + (sources.old if sources else 0)

    @property
    def unopenable(self) -> int:
        """Sealed values the scan after a run opened with neither key: written meanwhile by a
        pod on another key. The run then stops before its deletions; not in `left`, and
        never an all-clear."""
        return sum(c.neither for c in self.sealed.values())


def _state(new: bytes, old: bytes | None, field_name: str, sealed: bytes) -> tuple[str, bytes]:
    for state, key in ((NEW, new), (OLD, old)):
        if key is None:
            continue
        try:
            return state, secretbox.open_sealed(key, field_name, sealed)
        except secretbox.SealedError:
            pass
    return NEITHER, b""


Judged = tuple[Any, Any, str, bytes]  # (row, stored value, state, plaintext)


def _query(kind: _Sealed) -> Any:
    """The kind's rows in the order of their key: the pages walk it."""
    column = kind.table.c[kind.column]
    query = select(*(kind.table.c[k] for k in kind.keys), column)
    if kind.where is not None:
        query = query.where(kind.where)
    return query.order_by(*(kind.table.c[k] for k in kind.keys))


def _judge(kind: _Sealed, rows: Any, new: bytes, old: bytes | None) -> list[Judged]:
    found = []
    for row in rows:
        value = row._mapping[kind.column]
        sealed = kind.decode(value)
        if sealed is None:
            continue
        state, plain = _state(new, old, kind.field(row), sealed)
        found.append((row, value, state, plain))
    return found


def _scan(conn: Connection, kind: _Sealed, new: bytes, old: bytes | None) -> list[Judged]:
    """(row, stored value, state, plaintext) of every sealed value of `kind`, at once: for a
    check over few rows. A run walks `_pages` instead."""
    return _judge(kind, conn.execute(_query(kind)), new, old)


def _pages(engine: Engine, kind: _Sealed, new: bytes, old: bytes | None) -> Iterator[list[Judged]]:
    """The sealed values of `kind`, `PAGE` rows at a time, by keyset on the kind's one-column
    key, each page read in a short connection of its own. The generator keeps nothing of a
    page once it has handed it on; walk it with `_walk`, which drops its page too."""
    key = kind.table.c[kind.keys[0]]
    after: Any = None
    while True:
        query = _query(kind) if after is None else _query(kind).where(key > after)
        with engine.connect() as conn:
            rows = conn.execute(query.limit(PAGE)).all()
        if not rows:
            return
        after = rows[-1]._mapping[kind.keys[0]]  # skipped rows (plain verifiers) move it too
        last = len(rows) < PAGE
        judged = _judge(kind, rows, new, old)
        del rows
        yield judged
        del judged  # gone before the next page is read and judged
        if last:
            return


def _walk(
    engine: Engine,
    kind: _Sealed,
    new: bytes,
    old: bytes | None,
    take: Callable[[list[Judged]], None],
) -> None:
    """Hand each page of `kind` to `take`, and drop it before the next one is read: a `for`
    loop would keep the previous page bound while the next is decrypted, two pages of
    plaintexts at once. One page in hand is the bound hub/context/secrets.md states."""
    pages = _pages(engine, kind, new, old)
    page = next(pages, None)
    while page is not None:
        take(page)
        page = None
        page = next(pages, None)


def _count(rows: list[Judged]) -> Count:
    states = [state for _, _, state, _ in rows]
    return Count(already=states.count(NEW), old=states.count(OLD), neither=states.count(NEITHER))


def _count_pages(engine: Engine, kind: _Sealed, new: bytes, old: bytes | None) -> Count:
    """`_count` of every sealed value of `kind`, page by page: only the counts are kept."""
    total = Count()

    def add(page: list[Judged]) -> None:
        line = _count(page)
        total.already += line.already
        total.old += line.old
        total.neither += line.neither

    _walk(engine, kind, new, old, add)
    return total


def _reseal_pages(engine: Engine, kind: _Sealed, new: bytes, old: bytes | None) -> int:
    """Reseal every value of `kind` under the old key, page by page: each page is judged
    again as it is read, so a value written since the count is judged as it now stands."""
    done = [0]

    def reseal(page: list[Judged]) -> None:
        done[0] += _reseal(engine, kind, new, page)

    _walk(engine, kind, new, old, reseal)
    return done[0]


def _reseal(engine: Engine, kind: _Sealed, new: bytes, rows: list[Any]) -> int:
    """Reseal the rows under the old key, each only while it still holds the value read."""
    column = kind.table.c[kind.column]
    todo = [(row, value, plain) for row, value, state, plain in rows if state == OLD]
    labelled = {kind.key_id: secretbox.key_id(new)} if kind.key_id is not None else {}
    done = 0
    for start in range(0, len(todo), BATCH):
        with engine.begin() as conn:
            for row, value, plain in todo[start : start + BATCH]:
                match = and_(*(kind.table.c[k] == row._mapping[k] for k in kind.keys))
                sealed = kind.encode(secretbox.seal(new, kind.field(row), plain))
                result = conn.execute(
                    update(kind.table)
                    .where(match, column == value)
                    .values({kind.column: sealed, **labelled})
                )
                done += result.rowcount
    return done


def _known_addresses(conn: Connection) -> set[str]:
    """Every address a lock may be taken for that the database still holds, normalised."""
    values: set[str] = {BUDGET_LOCK}
    for column in (
        t.notification_settings.c.address_normalized,
        t.notification_settings.c.pending_address,
        t.pending_registration.c.address_normalized,
        t.account_registration.c.address_normalized,
    ):
        for value in conn.execute(select(column).where(column.is_not(None))).scalars():
            values.add(addresses.normalized(value))
    return values


def _digests(key: bytes, values: set[str]) -> set[str]:
    derived = secretbox.derive(key, addresses.LOCK_PURPOSE)
    return {
        hmac.new(derived, addresses.normalized(v).encode(), hashlib.sha256).hexdigest()
        for v in values
    }


def _locks(engine: Engine, new: bytes, old: bytes | None, dry_run: bool) -> dict[str, Count]:
    with engine.connect() as conn:
        known = _known_addresses(conn)
    keep, old_rows = _digests(new, known), _digests(old, known) if old is not None else set()
    counted: dict[str, Count] = {}
    for name, table in (
        ("address locks", t.address_lock),
        ("registration locks", t.registration_lock),
    ):
        with engine.connect() as conn:
            rows = list(conn.execute(select(table.c.digest)).scalars())
        gone = [d for d in rows if d not in keep]
        count = Count(already=len(rows) - len(gone), old=sum(1 for d in gone if d in old_rows))
        if dry_run:
            count.done = len(gone)
        else:
            # One row per transaction: a request locks an address's rows and then the budget's,
            # so a delete holding two lock rows at once could close a cycle with it.
            for digest in gone:
                with engine.begin() as conn:
                    result = conn.execute(delete(table).where(table.c.digest == digest))
                    count.done += result.rowcount
        counted[name] = count
    return counted


def _not_new(column: Any, new_id: str) -> Any:
    return or_(column.is_(None), column != new_id)


def _known_sources(engine: Engine, new_id: str, dry_run: bool) -> Count:
    not_new = _not_new(t.known_source.c.key_id, new_id)
    with engine.begin() as conn:
        total = conn.execute(select(func.count()).select_from(t.known_source)).scalar_one()
        stale = conn.execute(
            select(func.count()).select_from(t.known_source).where(not_new)
        ).scalar_one()
        done = stale if dry_run else conn.execute(delete(t.known_source).where(not_new)).rowcount
    with engine.connect() as conn:
        left = conn.execute(
            select(func.count()).select_from(t.known_source).where(not_new)
        ).scalar_one()
    return Count(done=done, already=int(total) - int(stale), old=int(left))


def _recovery_humans_where(conn: Connection, which: Any) -> int:
    """Enrolled humans with an unused recovery code that `which` selects; as
    `second_factor.tell_rotation` selects whom it tells."""
    code = t.recovery_code.c
    return int(
        conn.execute(
            select(func.count(func.distinct(code.human_id)))
            .select_from(t.recovery_code)
            .join(t.second_factor, t.second_factor.c.human_id == code.human_id)
            .where(t.second_factor.c.secret.is_not(None), code.used_at.is_(None), which)
        ).scalar_one()
    )


def _recovery_humans(conn: Connection, old_id: str) -> int:
    """Codes that end when the old key goes: under it, or from before key ids (the key in
    force then, the old one at the first rotation)."""
    key = t.recovery_code.c.key_id
    return _recovery_humans_where(conn, or_(key.is_(None), key == old_id))


def _recovery_dead(conn: Connection, new_id: str, old_id: str | None) -> int:
    """Codes under neither key: a key an earlier rotation removed. A code from before key ids
    is not among them: without a rotation it is under the key in force."""
    key = t.recovery_code.c.key_id
    live = [new_id] + ([old_id] if old_id else [])
    return _recovery_humans_where(conn, and_(key.is_not(None), key.not_in(live)))


def run(engine: Engine, new: bytes, old: bytes | None, *, dry_run: bool = False) -> Report:
    """Reseal, delete and count as the module says. A value that opens with neither key
    sets `refused` and nothing is written."""
    new_id = secretbox.key_id(new)
    report = Report(new_key_id=new_id, old_key_id=secretbox.key_id(old) if old else None)
    if report.old_key_id == new_id:
        # A key id is a 48-bit label: two keys may share one. The fingerprints and recovery
        # codes are told apart by it alone, so a shared id would count the old as new: refuse
        # before anything is read or written. Sealed values are judged by decryption anyway.
        report.refused = report.ids_collide = True
        return report
    # The whole check before the first write, page by page and keeping only counts: a value
    # that opens with neither key, on any page of any kind, refuses the run unwritten.
    report.sealed = {kind.name: _count_pages(engine, kind, new, old) for kind in SEALED_KINDS}
    if any(c.neither for c in report.sealed.values()):
        report.refused = True
        return report
    if dry_run:
        for line in report.sealed.values():
            line.done = line.old
    else:
        for kind in SEALED_KINDS:
            report.sealed[kind.name].done = _reseal_pages(engine, kind, new, old)
        for kind in SEALED_KINDS:  # what is left: rows written meanwhile under the old key
            after = _count_pages(engine, kind, new, old)
            line = report.sealed[kind.name]
            line.old, line.neither = after.old, after.neither
        if report.unopenable:
            # A pod on another key wrote while this ran: stop before deleting anything, so
            # the operator sees the partial run before its cleanup (review A3156).
            return report
    report.deleted = _locks(engine, new, old, dry_run)
    report.deleted["known sources"] = _known_sources(engine, new_id, dry_run)
    if not dry_run:
        # Normally a pod with both keys told them at its start; a run before any did tells.
        with engine.begin() as conn:
            report.told = second_factor.tell_rotation(conn, new, old)
    with engine.connect() as conn:
        if old is not None and report.old_key_id is not None:
            report.recovery_humans = _recovery_humans(conn, report.old_key_id)
            report.untold = second_factor.untold_about_rotation(conn, old)
        report.recovery_dead = _recovery_dead(conn, new_id, report.old_key_id)
    return report


def lines(report: Report, dry_run: bool) -> list[str]:
    """The run's output: no key, no value, no address; key ids only."""
    out = [
        f"new key id {report.new_key_id}, old key id "
        + (report.old_key_id or "none (MAITY_SECRET_KEY_OLD is not set: nothing to reseal)")
    ]
    if report.ids_collide:
        out.append(
            "refused: the two keys have the same key id, so rows labelled with it cannot be told "
            "apart; nothing read or written. Make another new key"
        )
        return out
    if report.refused:
        bad = ", ".join(f"{name} {c.neither}" for name, c in report.sealed.items() if c.neither)
        out.append(
            f"refused: value(s) that open with neither key: {bad}; nothing written. "
            "Check that MAITY_SECRET_KEY_OLD is the key being replaced"
        )
        return out
    verb, gone = ("would reseal", "would delete") if dry_run else ("resealed", "deleted")
    for name, c in report.sealed.items():
        out.append(f"{name}: {verb} {c.done}, already new {c.already}")
    for name, c in report.deleted.items():
        out.append(f"{name}: {gone} {c.done}, kept {c.already}")
    if report.recovery_humans:
        if not report.untold:
            told = f", {report.told} told by this run" if report.told else ""
            state = f"warned in the web and by mail{told}"
        else:  # a dry run: it tells nobody, so it names who a run or a start would tell
            state = (
                f"{report.untold} of them not warned yet: a start with both keys, or a run "
                "without --dry-run, warns them in the web and by mail"
            )
        out.append(
            f"recovery codes on the old key: {report.recovery_humans} human(s), {state}; their "
            "codes stop working when MAITY_SECRET_KEY_OLD is removed. Keep it until this line "
            "is gone, or accept that they lose them"
        )
    if report.recovery_dead:
        out.append(
            f"recovery codes on a removed key: {report.recovery_dead} human(s); those codes no "
            "longer work, and the security page shows these humans none left"
        )
    if report.unopenable:
        bad = ", ".join(f"{name} {c.neither}" for name, c in report.sealed.items() if c.neither)
        out.append(
            f"found after resealing, opening with neither key: {bad}; written meanwhile by a "
            "pod on another key, so nothing was deleted. Check every pod's keys and keep "
            "MAITY_SECRET_KEY_OLD"
        )
    out.append(f"left with old key {report.left}")
    if dry_run:
        out.append("dry run: nothing written")
    return out
