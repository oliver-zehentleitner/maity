"""The small helpers the hub's modules share instead of keeping copies (tsk-k25qqhygend8):
`chunks.slices` and `chunks.chunks(size=)`, `b64url`, `paging.encode_cursor` and
`paging.decode_cursor`, and `db.insert_ignoring_duplicates`."""

from __future__ import annotations

import base64
import binascii
import json
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Column, Engine, Integer, MetaData, String, Table, select
from sqlalchemy.dialects import mysql, postgresql, sqlite

from maity_hub import b64url, chunks, paging
from maity_hub.db import insert_ignoring_duplicates

# --- chunks ---------------------------------------------------------------------------------


def test_slices_keep_the_order_and_the_repeats_and_cut_at_the_size() -> None:
    items = ["c", "a", "c", "b", "a"]
    assert list(chunks.slices(items, 2)) == [["c", "a"], ["c", "b"], ["a"]]
    assert list(chunks.slices(items, 5)) == [items]
    assert list(chunks.slices([], 3)) == []
    with pytest.raises(ValueError):
        list(chunks.slices(items, 0))


def test_chunks_take_a_size_of_their_own_and_keep_chunk_without_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert list(chunks.chunks(["b", "a", "b", "c"], 2)) == [["a", "b"], ["c"]]
    monkeypatch.setattr(chunks, "CHUNK", 2)  # read at each call, as before
    assert list(chunks.chunks(["d", "c", "b", "a", "a"])) == [["a", "b"], ["c", "d"]]


# --- base64url ------------------------------------------------------------------------------


def _old_encode(raw: bytes) -> str:
    """What each copy wrote before (`auth.passwords`, `notifications.tokens`, …)."""
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


@pytest.mark.parametrize("size", [0, 1, 2, 3, 4, 31, 32, 33, 64])
def test_b64url_is_the_old_text_byte_for_byte_and_reads_it_back(size: int) -> None:
    raw = bytes((i * 37 + 251) % 256 for i in range(size))  # `-` and `_` among them
    text = b64url.encode(raw)
    assert text == _old_encode(raw) and "=" not in text
    assert b64url.decode(text) == raw
    assert b64url.decode(text + "=" * (-len(text) % 4)) == raw  # with its padding too


@pytest.mark.parametrize("text", ["!!!!", "AA!AA", "A.A?AA", "YWJj\n", " YWJj"])
def test_b64url_discards_what_is_outside_its_alphabet_as_every_old_copy_did(text: str) -> None:
    """Permissive on purpose (review of #2442): an ASCII character in neither the base64url
    nor the standard alphabet is discarded, as `base64.urlsafe_b64decode` without `validate`
    did in each copy it replaced; the result is pinned to that old decoder's."""
    old = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    assert b64url.decode(text) == old
    assert b64url.decode("!!!!") == b""


@pytest.mark.parametrize(("standard", "url_safe"), [("+/8=", "-_8="), ("+/8", "-_8")])
def test_b64url_reads_standard_plus_and_slash_as_their_url_safe_twins(
    standard: str, url_safe: str
) -> None:
    """The standard alphabet's `+` and `/` are not discarded: they keep their values, read as
    `-` and `_`, as the old copies read them (review of #2442)."""
    assert b64url.decode(standard) == b64url.decode(url_safe) == b"\xfb\xff"
    assert b64url.decode(standard) == base64.urlsafe_b64decode(url_safe.ljust(4, "="))


def test_b64url_refuses_what_is_not_base64url_as_the_callers_expect() -> None:
    with pytest.raises(binascii.Error):
        b64url.decode("abcde")  # one character too many for any length
    with pytest.raises(ValueError):
        b64url.decode("ä")


# --- JSON cursors ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [
        ["2026-12-06T08:00:00.000001+00:00", 2, 17],  # notifications.listing
        {"s": "agent", "k": [1, "maity", "req-x"]},  # routes.requests
        [42, '["merge", null, null, null]', "asc"],  # routes.ticker
        ["seq", 7, "0123456789abcdef"],  # paging's own
    ],
)
def test_a_cursor_is_the_old_text_byte_for_byte(value: Any) -> None:
    old = base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")
    assert paging.encode_cursor(value) == old
    assert paging.decode_cursor(old) == value


@pytest.mark.parametrize("text", ["%%%", "abcde", b64url.encode(b"not json"), "ä"])
def test_a_cursor_that_does_not_decode_raises_value_error(text: str) -> None:
    with pytest.raises(ValueError):
        paging.decode_cursor(text)


# --- INSERT ignoring duplicates -------------------------------------------------------------

probe_metadata = MetaData()
probe = Table(
    "shared_helpers_probe",
    probe_metadata,
    Column("id", String(16), primary_key=True),
    Column("n", Integer, nullable=False),
)


@pytest.mark.parametrize(
    ("module", "expected"),
    [
        (postgresql, "ON CONFLICT DO NOTHING"),
        (sqlite, "ON CONFLICT DO NOTHING"),
        (mysql, "INSERT IGNORE INTO"),  # MariaDB too
    ],
)
def test_the_statement_fits_each_engine(module: Any, expected: str) -> None:
    dialect = module.dialect()
    conn: Any = SimpleNamespace(dialect=dialect)
    statement = insert_ignoring_duplicates(conn, probe).values(id="a", n=1)
    assert expected in str(statement.compile(dialect=dialect))


def test_a_duplicate_key_is_skipped_and_the_first_row_stays(engine: Engine) -> None:
    probe_metadata.create_all(engine)
    try:
        with engine.begin() as conn:
            conn.execute(insert_ignoring_duplicates(conn, probe).values(id="a", n=1))
            conn.execute(
                insert_ignoring_duplicates(conn, probe),
                [{"id": "a", "n": 2}, {"id": "b", "n": 3}],
            )
            rows = conn.execute(select(probe.c.id, probe.c.n).order_by(probe.c.id)).all()
        assert [tuple(r) for r in rows] == [("a", 1), ("b", 3)]
        if engine.dialect.name in ("postgresql", "sqlite"):  # RETURNING (the helper's note)
            with engine.begin() as conn:
                again = insert_ignoring_duplicates(conn, probe).values(id="a", n=4)
                assert conn.execute(again.returning(probe.c.id)).first() is None
                fresh = insert_ignoring_duplicates(conn, probe).values(id="c", n=5)
                assert conn.execute(fresh.returning(probe.c.id)).scalar_one() == "c"
    finally:
        probe_metadata.drop_all(engine)
