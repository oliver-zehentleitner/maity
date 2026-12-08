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
