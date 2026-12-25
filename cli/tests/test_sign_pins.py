"""Fixed vectors for the string a signed request signs (§2.2, `sign.canonical_string`), and the
headers `sign_headers` sends with it. The hub pins the same strings in
hub/tests/test_secrets_signing_pins.py, so CLI and hub agree byte for byte."""

from __future__ import annotations

import hashlib
import hmac

import pytest

from maity import sign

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
    text = sign.canonical_string(
        "post", PATH, QUERY, STAMP, NONCE, body, on_request=on_request, for_member=for_member
    )
    assert text.encode("utf-8") == expected.encode("utf-8")


@pytest.mark.parametrize(("on_request", "for_member", "body", "expected"), CANONICAL)
def test_sign_headers_signs_the_pinned_string(
    monkeypatch: pytest.MonkeyPatch,
    on_request: str | None,
    for_member: str | None,
    body: bytes,
    expected: str,
) -> None:
    monkeypatch.setattr(sign, "new_nonce", lambda: NONCE)
    key = sign.SigningKey("crd-1", b"k" * 32)
    headers = sign.sign_headers(
        key,
        "POST",
        PATH,
        QUERY,
        body,
        int(STAMP),
        on_request=on_request,
        for_member=for_member,
    )
    signature = hmac.new(b"k" * 32, expected.encode("utf-8"), hashlib.sha256).hexdigest()
    assert headers["Maity-Signature"] == signature
    assert headers.get("Maity-On-Request") == on_request
    assert headers.get("Maity-For") == for_member
