"""Fixed vectors for two mappings that must not move by a byte: the id a chat-access request
gets from its history (`chat_request._request_id`, through `ids.derived_id`), and the string a
signed request signs (§2.2, `auth.credentials.canonical_string`). The CLI pins the same strings in
cli/tests/test_sign_pins.py, so hub and CLI agree byte for byte."""

from __future__ import annotations

import re
from types import SimpleNamespace
from typing import Any

import pytest

from maity_hub import chat_request, ids, mentions
from maity_hub.auth import credentials


class _Closed:
    """A connection whose one query, the owner's closed requests, answers `rows`."""

    def __init__(self, rows: list[Any]) -> None:
        self.rows = rows

    def execute(self, _query: Any) -> Any:
        return SimpleNamespace(all=lambda: self.rows)


def _closed(side: str, asked: int) -> list[Any]:
    mine = [SimpleNamespace(proposal={"kind": chat_request.KIND, "side": side})] * asked
    other_side = SimpleNamespace(proposal={"kind": chat_request.KIND, "side": "hum-other"})
    other_kind = SimpleNamespace(proposal={"kind": "foreign_agent_change", "side": side})
    return [*mine, other_side, other_kind, SimpleNamespace(proposal=None)]


# (owner, side, closed requests of the pair) -> the id; the seed is f"{KIND}|{owner}|{side}|{n}".
REQUEST_IDS = [
    ("hum-0000000000aa", "hum-0000000000bb", 0, "req-6r64rmyw7m5z"),
    ("hum-0000000000aa", "hum-0000000000bb", 1, "req-x978mbd8wb6z"),
    ("hum-0000000000aa", "hum-0000000000bb", 7, "req-mmgbw9gtnntk"),
    ("hum-zzzzzzzzzzzz", "org-x", 0, "req-58e86rj5tede"),
    ("hum-ü", "hum-日本", 12, "req-bs0d9pj4wz6t"),
]


@pytest.mark.parametrize(("owner", "side", "asked", "expected"), REQUEST_IDS)
def test_the_chat_access_request_id_is_pinned(
    owner: str, side: str, asked: int, expected: str
) -> None:
    conn: Any = _Closed(_closed(side, asked))
    assert chat_request._request_id(conn, owner, side) == expected


@pytest.mark.parametrize(("owner", "side", "asked", "expected"), REQUEST_IDS)
def test_derived_id_maps_the_seed_as_the_request_id_did(
    owner: str, side: str, asked: int, expected: str
) -> None:
    seed = f"{chat_request.KIND}|{owner}|{side}|{asked}".encode()
    assert ids.derived_id("request", seed) == expected
    assert ids.has_shape("request", expected)


def test_one_instance_pattern_for_the_hub() -> None:
    assert ids.INSTANCE_RE == r"[2-9a-hjkmnp-z]{4,5}"
    assert ids.INSTANCE_PATTERN.pattern == r"[2-9a-hjkmnp-z]{4,5}"
    assert mentions._SUFFIX.pattern == r"#([2-9a-hjkmnp-z]{4,5})"
    one = re.compile(ids.INSTANCE_RE.replace("{4,5}", ""))
    assert "".join(c for c in map(chr, range(128)) if one.fullmatch(c)) == ids.INSTANCE_ALPHABET


EMPTY_SHA = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
BODY = b'{"a":1}'
BODY_SHA = "015abd7f5cc57a2dd94b7590f04ad8084273905ee33ec5cebeae62276a97f862"
PATH = "/api/v1/projects/oliver/maity/tasks"
QUERY = "after=1&limit=20"
STAMP = "1792000000"
NONCE = "n0nce-AAAAAAAAAAAAAAAAAA"
HEAD = f"MAITY-HMAC-V1\nPOST\n{PATH}\n{QUERY}\n{STAMP}\n{NONCE}\n"

# (on_request, for_member, body) -> the exact canonical string.
CANONICAL = [
    (None, None, b"", f"{HEAD}{EMPTY_SHA}"),
    (None, None, BODY, f"{HEAD}{BODY_SHA}"),
    ("req-0091", None, BODY, f"{HEAD}req-0091\n{BODY_SHA}"),
    (None, "agt-served", BODY, f"{HEAD}for:agt-served\n{BODY_SHA}"),
    ("req-0091", "agt-served", BODY, f"{HEAD}req-0091\nfor:agt-served\n{BODY_SHA}"),
]


@pytest.mark.parametrize(("on_request", "for_member", "body", "expected"), CANONICAL)
def test_the_canonical_string_is_pinned(
    on_request: str | None, for_member: str | None, body: bytes, expected: str
) -> None:
    text = credentials.canonical_string(
        "post",
        PATH.encode(),
        QUERY.encode(),
        STAMP,
        NONCE,
        body,
        on_request=on_request,
        for_member=for_member,
    )
    assert text.encode("utf-8") == expected.encode("utf-8")
