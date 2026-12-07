"""The limit command: `limit` tells the hub the session stops for a provider limit until a
given time; split out of cli.py."""

from __future__ import annotations

import argparse
from typing import Any

from maity import (
    textsafe,
)
from maity.commands.common import (
    _done,
    _text,
    cli_time,
)
from maity.session import (
    Session,
)

# --- the limit (§6.12) --------------------------------------------------------------------------

LIMIT_MAX = 7 * 24 * 3600


def limit_until(value: str, now: float | None = None) -> str:
    """`--until` for `maity limit`: forward, at most 7 days."""
    return cli_time("--until", value, 1, now, LIMIT_MAX)


def cmd_limit(args: argparse.Namespace) -> int:
    """`POST /me/limit` before the session stops for a provider limit (§6.12); the next
    `maity resume` clears it."""
    body: dict[str, Any] = {"until": limit_until(args.until)}
    if args.reason:
        body["reason"] = _text(args.reason, "--reason")
    answer = Session(args.options).client.call("POST", "/me/limit", body=body)
    until = textsafe.get(answer, "availability", "until") or body["until"]
    return _done(args, answer, f"limited until {textsafe.inline(until)}")
