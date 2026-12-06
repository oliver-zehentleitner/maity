"""The helpers every image path shares (`image_tools`), and the avatar clean-up a deleted
account takes (`avatars.remove_all`)."""

from __future__ import annotations

import hashlib

import pytest
from sqlalchemy import Engine, insert, select

from maity_hub import attachments, avatars, clock, image_tools, middleware
from maity_hub import tables as t

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 8
JPEG = b"\xff\xd8\xff\xe0" + b"\0" * 8
WEBP = b"RIFF\0\0\0\0WEBPVP8 "


@pytest.mark.parametrize(
    ("data", "still", "with_gif"),
    [(PNG, "image/png", "image/png"), (JPEG, "image/jpeg", "image/jpeg"),
     (WEBP, "image/webp", "image/webp"), (b"RIFF\0\0\0\0WEBP", "image/webp", "image/webp"),
     (b"GIF87a\0\0", None, "image/gif"), (b"GIF89a\0\0", None, "image/gif"),
     (b"RIFF\0\0\0\0WEB", None, None), (b"RIFF\0\0\0\0WAVE", None, None),
     (b"GIF88a\0\0", None, None), (b"<svg/>", None, None), (b"", None, None)],
)  # fmt: skip
def test_the_type_comes_from_the_magic_bytes_and_a_gif_only_where_allowed(
    data: bytes, still: str | None, with_gif: str | None
) -> None:
    assert image_tools.sniff(data) == still  # a logo, a banner, an avatar
    assert image_tools.sniff(data, allow=image_tools.WITH_GIF) == with_gif  # an attachment


@pytest.mark.parametrize(
    ("header", "plain", "aliased"),
    [("image/PNG; charset=x", "image/png", "image/png"), ("image/jpg", "image/jpg", "image/jpeg"),
     (" IMAGE/JPG ;q=1", "image/jpg", "image/jpeg"), ("image/jpeg", "image/jpeg", "image/jpeg"),
     ("text/plain", "text/plain", "text/plain"), ("", "", ""), (None, "", "")],
)  # fmt: skip
def test_the_declared_type_is_bare_and_jpg_is_jpeg_only_with_the_alias(
    header: str | None, plain: str, aliased: str
) -> None:
    assert image_tools.declared_type(header) == plain
    assert image_tools.declared_type(header, jpg_alias=True) == aliased


def test_the_etag_is_the_quoted_start_of_the_sha256() -> None:
    assert image_tools.etag(b"abc") == '"' + hashlib.sha256(b"abc").hexdigest()[:32] + '"'


def test_one_table_gives_the_stored_type_and_the_extension() -> None:
    assert {kind: tuple(stored) for kind, stored in image_tools.STORED.items()} == {
        "image/png": ("image/png", ".png"),
        "image/jpeg": ("image/jpeg", ".jpg"),
        "image/webp": ("image/webp", ".webp"),
        "image/gif": ("image/png", ".png"),  # its first frame, as a PNG
    }
    named = {
        ("", "image/gif"): "attachment.png",
        ("cat.GIF", "image/gif"): "cat.png",
        ("cat", "image/gif"): "cat.png",
        ("", "image/jpeg"): "attachment.jpg",
        ("..", "image/webp"): "attachment.webp",
        ("", None): "attachment",
        ("a.gif", "image/png"): "a.gif",
    }
    for (raw, kind), name in named.items():
        assert attachments.clean_name(raw, image_type=kind) == name, (raw, kind)


def test_the_cap_and_the_headers_are_defined_once() -> None:
    assert middleware.IMAGE_CAP == image_tools.CAP == 1024 * 1024
    revalidated = {**image_tools.HEADERS, "Cache-Control": "private, no-cache"}
    assert revalidated == image_tools.NO_CACHE_HEADERS
    assert avatars.HEADERS == avatars.STAND_IN_HEADERS == revalidated
    assert image_tools.HEADERS["Cache-Control"] == "private, max-age=21600"


def test_remove_all_takes_every_image_and_size_of_the_owner_and_nobody_elses(
    migrated: Engine,
) -> None:
    with migrated.begin() as conn:
        for owner in ("hum-gone", "hum-stays"):
            for source in ("uploaded", "forge"):
                conn.execute(
                    insert(t.avatar_image).values(
                        owner_id=owner, source=source, data=b"x", etag='"e"', updated_at=clock.now()
                    )
                )
                conn.execute(
                    insert(t.avatar_size).values(
                        owner_id=owner,
                        source=source,
                        size=32,
                        base_etag='"e"',
                        data=b"y",
                        etag='"s"',
                    )
                )
        avatars.remove_all(conn, "hum-gone")
        for table in (t.avatar_image, t.avatar_size):
            left = sorted(conn.execute(select(table.c.owner_id, table.c.source)).all())
            assert left == [("hum-stays", "forge"), ("hum-stays", "uploaded")], table.name
