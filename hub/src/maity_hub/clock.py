"""The hub's clock: the only time in the system (docs/api.md §1.2).

Tests replace `now` to move time; everything that dates or compares calls it.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

_source: Callable[[], datetime] = lambda: datetime.now(UTC)  # noqa: E731


def now() -> datetime:
    return _source()


def set_source(source: Callable[[], datetime]) -> None:
    global _source
    _source = source


def reset() -> None:
    set_source(lambda: datetime.now(UTC))


def rfc3339(moment: datetime, *, millis: bool = False) -> str:
    """`2026-10-21T13:41:10Z`, or with milliseconds for the server-time header. `isoformat`, not
    `strftime`: glibc's `%Y` writes year 500 as `500`, and the hub takes the years 1 to 9999
    (`models.Timestamp`), so a stored early date is served with its four digits."""
    moment = moment.astimezone(UTC).replace(tzinfo=None)
    return moment.isoformat(timespec="milliseconds" if millis else "seconds") + "Z"


def rfc3339_or_none(moment: datetime | None) -> str | None:
    """`rfc3339(moment)`, or None for no moment: a nullable time as the API shows it."""
    return rfc3339(moment) if moment is not None else None


ts = rfc3339_or_none  # the short name the views write a nullable time with


def parse_rfc3339(value: str) -> datetime:
    """A written time as a datetime, naive when it names no offset; `ValueError` when it does not
    read. The hub's one reader of a stored, sent or forge time: a caller that wants strict
    RFC 3339 matches its pattern first (`models.RFC3339`), one that wants an aware time checks
    `tzinfo`.

    Every `Z` reads as `+00:00`; keep the replacement. `fromisoformat` takes a trailing `Z`
    itself since Python 3.11, but reads a `Z` elsewhere otherwise: as the date-time separator
    (`2026-12-13Z12` is a time to it and an error here) or not at all (`2026-12-13Z`,
    `2026-12-13ZZ` are errors to it and times here). Over about 110,000 fuzzed strings the two
    disagreed on 230, so dropping it would change what the callers accept
    (`tests/test_rfc3339_parse.py`; hub/context/persistence.md, 64760595)."""
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def parse_rfc3339_or_none(value: object) -> datetime | None:
    """`parse_rfc3339(value)`, or None for a value that is not a string or does not read."""
    if not isinstance(value, str):
        return None
    try:
        return parse_rfc3339(value)
    except ValueError:
        return None
