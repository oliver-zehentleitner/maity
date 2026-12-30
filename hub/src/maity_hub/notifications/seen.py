"""Where a security event came from, as the security mails and the bell's titles name it: the
browser, the system and the address, each in the human's words when it is missing
(hub/context/notifications.md, "Where a security event came from is one value helper").
Missing means empty or None, as every caller tested it before. Only the values: each mail and
title keeps its own sentence."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from maity_hub import catalog


def seen(language: object, browser: str | None, os: str | None, ip: str | None) -> dict[str, str]:
    """`browser`, `os` and `ip` for a sentence: "a browser on an unknown system, an unknown
    address" where nothing is known."""
    notify, mail = catalog.section("notify", language), catalog.section("mail", language)
    return {
        "browser": browser or notify["a_browser"],
        "os": os or notify["unknown_os"],
        "ip": ip or mail["unknown_ip"],
    }


def seen_of(language: object, data: Mapping[str, Any]) -> dict[str, str]:
    """`seen` of an account record's data."""
    return seen(language, data.get("browser"), data.get("os"), data.get("ip"))


def labelled(language: object, data: Mapping[str, Any]) -> dict[str, str]:
    """`browser`, `os` and `ip` for labelled lines ("Browser: unknown"), where a sentence's
    words would read wrong after the label."""
    unknown = catalog.section("mail", language)["unknown"]
    return {key: data.get(key) or unknown for key in ("browser", "os", "ip")}
