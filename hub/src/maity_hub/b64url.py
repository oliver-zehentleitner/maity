"""base64url without padding (RFC 4648 §5): one pair for the bytes the hub writes into
tokens, cursors, positions, password hashes, credentials and JWT parts.

A leaf module: it imports nothing of the hub, so `auth.passwords` and the notification tokens
use it without loading `paging` (which reads `cards` and the tables). The JSON cursors use it
through `paging.encode_cursor` and `paging.decode_cursor`. The output is the one each copy
wrote before, byte for byte: positions and tokens are stored or mailed, and cursors are held by
clients.
"""

from __future__ import annotations

import base64


def encode(raw: bytes) -> str:
    """`raw` as base64url, the trailing `=` left off."""
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode(text: str) -> bytes:
    """The bytes of a base64url text with or without its padding.

    Permissive, as every copy it replaces was (`base64.urlsafe_b64decode` without
    `validate`), in two ways:
    - the standard alphabet's `+` and `/` are read as `-` and `_`, so `"+/8="` and `"-_8="`
      both decode to `b"\\xfb\\xff"`;
    - an ASCII character in neither alphabet (nor `=`) is discarded, not refused, so `"!!!!"`
      decodes to `b""`.

    The padding is reckoned from the text as given, before the discarding, so what remains
    decodes or fails by that count. Tightening it would refuse texts the hub accepted before,
    a change to the wire contract, so it stays. A length that cannot be base64 (`"abcde"`)
    raises `binascii.Error`, and a character outside ASCII raises `ValueError` (its base
    class). Each caller maps either to its own refusal, and each checks what it decoded (a MAC,
    an AEAD tag, a JSON shape), which a discarded or re-read character cannot pass by
    accident."""
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
