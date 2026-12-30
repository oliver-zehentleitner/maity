"""One Content-Length rule for every request (`net.content_length`): exactly one header line of
ASCII digits alone. The forge webhook (§17.4) refuses any other as `413 payload_too_large`
before its body; every other route takes it as no declared length, pre-checks nothing by it and
still reads at most its cap."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from sqlalchemy import Engine

from maity_hub import body as body_reader
from maity_hub import forge_webhook, net
from tests import flow
from tests.conftest import ClientFactory

HOOK = "/api/v1/projects/maintainer/maity/forge/webhook"
OVER = b"100000"  # over the default cap of 64 KiB, under the webhook's 1 MiB

# A declared length in every form the rule refuses: a sign, a space or tab around it, a comma
# list, digits that are not ASCII, and a repeated line with the same and with another value.
REFUSED: list[tuple[str, list[bytes]]] = [
    ("plus", [b"+" + OVER]),
    ("minus", [b"-5"]),
    ("space-before", [b" " + OVER]),
    ("space-after", [OVER + b" "]),
    ("tab-before", [b"\t" + OVER]),
    ("empty", [b""]),
    ("comma-list", [OVER + b", " + OVER]),
    ("underscore", [b"100_000"]),
    ("superscript-two", ["²".encode("latin-1")]),
    ("repeated-same", [OVER, OVER]),
    ("repeated-other", [OVER, b"2"]),
]


@pytest.mark.parametrize(
    ("lines", "length"),
    [
        ([b"5"], 5),
        ([b"0"], 0),
        ([b"007"], 7),
        ([b"1048577"], 1048577),
        ([], None),
        *[(lines, None) for _, lines in REFUSED],
        ([b"9" * 5000], None),  # past `int`'s limit on decimal digits: no number either
    ],
)
def test_one_line_of_ascii_digits_alone_is_a_length(lines: list[bytes], length: int | None) -> None:
    scope = {"headers": [(b"content-length", line) for line in lines]}
    assert net.content_length(scope) == length


def test_the_header_name_is_matched_in_any_case() -> None:
    assert net.content_length({"headers": [(b"Content-Length", b"5")]}) == 5
    assert net.header_values({"headers": [(b"HOST", b"a"), (b"host", b"b")]}, b"host") == ["a", "b"]


def _drive(
    client: Any, method: str, path: str, lines: list[bytes], chunks: list[bytes] | None = None
) -> tuple[int, str, int]:
    """The request driven at the hub itself with these Content-Length lines and a body of
    `chunks` (an empty one by default): its status, `Maity-Error` and how often the hub asked
    for the body."""
    asked = [0]
    body = chunks or [b""]

    async def receive() -> dict[str, object]:
        asked[0] += 1
        index = min(asked[0], len(body)) - 1
        return {"type": "http.request", "body": body[index], "more_body": asked[0] < len(body)}

    sent: list[dict[str, Any]] = []

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    scope = {
        "type": "http", "http_version": "1.1", "method": method, "scheme": "https",
        "path": path, "raw_path": path.encode(), "root_path": "",
        "query_string": b"", "server": ("hub.example", 443),
        "client": ("203.0.113.9", 1),
        "headers": [
            (b"host", b"hub.example"),
            (b"content-type", b"application/json"),
            (b"x-hub-signature-256", b"sha256=" + b"0" * 64),
            (b"x-github-event", b"ping"),
            *[(b"content-length", line) for line in lines],
        ],
    }  # fmt: skip
    flow.drive(client, scope, receive, send)
    start = sent[0]
    error = dict(start["headers"]).get(b"maity-error", b"").decode()
    return start["status"], error, asked[0]


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    for limiter in (forge_webhook.VERIFIED, forge_webhook.UNVERIFIED, forge_webhook.NOBODY):
        limiter.reset()
    owner = flow.human(make_client, migrated)
    flow.project(owner, "maity")
    return owner


def test_the_webhook_reads_a_body_of_one_plain_length(owner: flow.Human) -> None:
    assert _drive(owner.client, "POST", HOOK, [b"2"]) == (401, "webhook_signature", 1)


@pytest.mark.parametrize("lines", [lines for _, lines in REFUSED], ids=[n for n, _ in REFUSED])
def test_the_webhook_refuses_any_other_length_before_its_body(
    owner: flow.Human, lines: list[bytes]
) -> None:
    assert _drive(owner.client, "POST", HOOK, lines) == (413, "payload_too_large", 0)


def test_the_webhook_refuses_a_length_too_long_for_int_as_any_other(owner: flow.Human) -> None:
    assert _drive(owner.client, "POST", HOOK, [b"9" * 5000]) == (413, "payload_too_large", 0)


def test_a_plain_length_over_the_cap_is_refused_unread(owner: flow.Human) -> None:
    assert _drive(owner.client, "PATCH", "/api/v1/me", [OVER]) == (413, "payload_too_large", 0)


@pytest.mark.parametrize("lines", [lines for _, lines in REFUSED], ids=[n for n, _ in REFUSED])
def test_any_other_length_pre_checks_nothing_and_the_capped_read_decides(
    owner: flow.Human, lines: list[bytes]
) -> None:
    # Not refused by the declared number: the body is read, at most up to the cap, and the
    # route answers (here: no caller). Before, a sign, a space or the first of several lines
    # was taken as the number and refused unread.
    assert _drive(owner.client, "PATCH", "/api/v1/me", lines) == (401, "unauthenticated", 1)


def test_an_oversized_body_with_a_signed_length_is_refused_once_the_cap_is_reached(
    owner: flow.Human,
) -> None:
    # `+N` is no length now, so nothing is refused before the body: the body is read in 16 KiB
    # pieces until it passes the 64 KiB cap (the fifth piece), and only then refused with 413.
    # No piece after that is asked for, and none is refused before the first.
    piece = b"x" * (16 * 1024)
    status, code, asked = _drive(
        owner.client, "PATCH", "/api/v1/me", [b"+" + OVER], chunks=[piece] * 8
    )
    assert (status, code, asked) == (413, "payload_too_large", 5)


def test_one_piece_over_the_cap_is_refused_as_the_route_refuses_it(owner: flow.Human) -> None:
    whole = b"x" * (100 * 1024)  # one ASGI message over the 64 KiB cap
    status, code, asked = _drive(owner.client, "PATCH", "/api/v1/me", [b"+" + OVER], [whole])
    assert (status, code, asked) == (413, "payload_too_large", 1)


class _Kept:
    """The reader's buffer, noting the most it ever held."""

    most = 0

    def __init__(self) -> None:
        self.data = bytearray()

    def __iadd__(self, other: bytes) -> _Kept:
        self.data += other
        _Kept.most = max(_Kept.most, len(self.data))
        return self

    def __len__(self) -> int:
        return len(self.data)

    def __bytes__(self) -> bytes:
        return bytes(self.data)


@pytest.mark.parametrize(
    ("pieces", "kept"),
    [
        ([b"x" * 65], 0),  # one piece over the cap
        ([b"x" * 50, b"x" * 20], 50),  # the second piece would cross it
        ([b"x" * 64, b"x"], 64),  # the cap is full; one byte more is over it
    ],
)
def test_the_capped_reader_checks_each_piece_before_keeping_it(
    monkeypatch: pytest.MonkeyPatch, pieces: list[bytes], kept: int
) -> None:
    monkeypatch.setattr(body_reader, "bytearray", _Kept, raising=False)
    _Kept.most = 0
    sent = iter(pieces)

    async def receive() -> dict[str, object]:
        piece = next(sent)
        return {"type": "http.request", "body": piece, "more_body": piece is not pieces[-1]}

    assert asyncio.run(body_reader.read(receive, 64)) is body_reader.TOO_LARGE
    assert _Kept.most == kept and _Kept.most <= 64


def test_the_capped_reader_takes_a_body_of_exactly_the_cap() -> None:
    pieces = iter([b"x" * 40, b"x" * 24])

    async def receive() -> dict[str, object]:
        piece = next(pieces)
        return {"type": "http.request", "body": piece, "more_body": len(piece) == 40}

    assert asyncio.run(body_reader.read(receive, 64)) == b"x" * 64
