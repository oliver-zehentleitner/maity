"""The profile command: `profile avatar` sets or removes the member's own avatar image; split
out of cli.py."""

from __future__ import annotations

import argparse
from typing import Any

from maity import (
    textsafe,
)
from maity.commands.common import (
    _done,
    _own_only,
    _placed_read,
    avatar_type,
)
from maity.session import (
    EXIT_REFUSED,
    Session,
    UsageError,
    _err,
)

AVATAR_MAX = 1024 * 1024  # §6.10: at most 1 MiB; the hub checks the pixels


def cmd_profile_avatar(args: argparse.Namespace) -> int:
    """`PUT /me/avatar` with the file as it is, or `DELETE /me/avatar` (§6.10, §13)."""
    _own_only(args.options, "profile avatar")
    if args.remove == bool(args.file):
        raise UsageError("give an image file, or --remove")
    if args.remove:
        answer = Session(args.options).client.call("DELETE", "/me/avatar")
        return _done(args, answer, f"avatar removed; now {_avatar_line(answer)}")
    placed = _placed_read(args.file, "the image", AVATAR_MAX)
    try:
        if placed is not None:
            data = placed
        else:
            with open(args.file, "rb") as fh:
                data = fh.read(AVATAR_MAX + 1)
    except OSError as exc:
        raise UsageError(f"cannot read {args.file}: {exc.strerror}") from None
    kind = avatar_type(data)
    if kind is None:
        _err(f"refused: {args.file} is not a PNG, JPEG or WebP image (read from its first bytes)")
        return EXIT_REFUSED
    if len(data) > AVATAR_MAX:
        _err(f"refused: {args.file} is larger than 1 MiB; scale it down first")
        return EXIT_REFUSED
    answer = Session(args.options).client.call("PUT", "/me/avatar", raw=data, content_type=kind)
    return _done(args, answer, f"avatar set: {_avatar_line(answer)}")


def _avatar_line(answer: Any) -> str:
    url = textsafe.get(answer, "avatar_url")
    source = textsafe.get(answer, "avatar_source")
    if url is None:
        return "no image (the generated avatar is shown)"
    return f"{textsafe.inline(url)} ({textsafe.inline(source or 'unknown source')})"
