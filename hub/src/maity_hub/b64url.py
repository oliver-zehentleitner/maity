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
    """The bytes of a base64url text with or without its padding. A text that is not base64
    raises `binascii.Error`, a text with a character outside ASCII `ValueError` (its base
    class); each caller maps either to its own refusal."""
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
