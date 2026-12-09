"""What the hub's image paths share: a project's logo and banner (`images`, docs/api.md
§11.2), a member's picture (`avatars`, §6.10) and an attachment's image (`attachments`,
§8.7). The type by its magic bytes, the declared `Content-Type`, the `ETag`, the headers an
image answer carries, the upload cap and the type an image is stored as.
"""

from __future__ import annotations

import hashlib
from typing import NamedTuple

# An uploaded logo, banner or avatar may be up to 1 MiB (docs/api.md §1.7, §11.2, §6.10); a
# forge image is read up to the same cap. The middleware enforces it on the body.
CAP = 1024 * 1024

PNG, JPEG, WEBP, GIF = "image/png", "image/jpeg", "image/webp", "image/gif"
# What a logo, a banner and an avatar may be; an attachment's image may also be a GIF.
STILL = (PNG, JPEG, WEBP)
WITH_GIF = (*STILL, GIF)

# Every image answer: never sniffed, never run, read only by the hub's own pages. The project
# images keep this `Cache-Control`; the others replace it.
HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; sandbox",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cache-Control": "private, max-age=21600",
}
# Revalidated on every use: an avatar, the stand-in for an avatar size, an attachment.
NO_CACHE_HEADERS = {**HEADERS, "Cache-Control": "private, no-cache"}


class Stored(NamedTuple):
    """How an accepted image is stored: its type after decoding, and the extension a name
    without one gets."""

    type: str
    extension: str


# By the sniffed type. A GIF keeps its first frame, as a PNG.
STORED = {
    PNG: Stored(PNG, ".png"),
    JPEG: Stored(JPEG, ".jpg"),
    WEBP: Stored(WEBP, ".webp"),
    GIF: Stored(PNG, ".png"),
}


def sniff(data: bytes, allow: tuple[str, ...] = STILL) -> str | None:
    """The image type by its magic bytes, never by a name or a declared type; None for
    anything else and for a type not in `allow`."""
    found = None
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        found = PNG
    elif data.startswith(b"\xff\xd8\xff"):
        found = JPEG
    elif len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        found = WEBP
    elif data[:6] in (b"GIF87a", b"GIF89a"):
        found = GIF
    return found if found in allow else None


def declared_type(header: str | None, *, jpg_alias: bool = False) -> str:
    """The `Content-Type` as a bare lower-case `type/subtype`, "" without one. With
    `jpg_alias`, `image/jpg` is JPEG: an attachment upload takes it (§8.7), a logo, banner or
    avatar does not."""
    value = (header or "").split(";", 1)[0].strip().lower()
    return JPEG if jpg_alias and value == "image/jpg" else value


def etag(data: bytes) -> str:
    """The strong `ETag` of image bytes: the first 32 hex digits of their SHA-256, quoted."""
    return '"' + hashlib.sha256(data).hexdigest()[:32] + '"'
