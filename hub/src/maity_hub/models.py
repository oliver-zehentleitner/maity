"""Request bodies: strict, so that an unknown field is `invalid` (§1.1)."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Annotated, Any

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
)
from pydantic_core import PydanticCustomError

from maity_hub.plain_text import plain_name

HANDLE_PATTERN = r"^[a-z0-9][a-z0-9-]{1,30}$"
SLUG_PATTERN = r"^[a-z0-9][a-z0-9-]{1,62}$"

# RFC 3339 with its offset: a time without one is never read as some local time.
RFC3339 = re.compile(
    r"\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(\.\d{1,9})?([Zz]|[+-]\d{2}:\d{2})", re.ASCII
)
OUT_OF_RANGE = "a timestamp falls in the years 1 to 9999 once in UTC"


def in_utc(moment: datetime) -> datetime | None:
    """`moment` in UTC, or None when it falls outside the years 1 to 9999 there: a time such as
    `0001-01-01T00:00:00+02:00` is in range as written, and its conversion raises
    `OverflowError`, which would otherwise be a 500 wherever the hub first converts it.

    `moment` must be aware: a caller refuses a naive time first, with its own reason
    (`AwareDatetime`, `needs_a_zone`, the RFC 3339 pattern). A naive one would be read as the
    host's local time, and at the edges `astimezone` raises `ValueError`, not `OverflowError`."""
    try:
        return moment.astimezone(UTC)
    except OverflowError:
        return None


def _rfc3339_text(value: Any) -> Any:
    """An RFC 3339 string (§1.1): its text is checked before pydantic reads it, which would
    take a number or a numeric string ("42") as seconds since 1970. `null` only reaches this
    for a required field, which refuses it as a field without `null` would."""
    if not isinstance(value, str):
        raise PydanticCustomError("datetime_type", "a timestamp is an RFC 3339 string")
    if not RFC3339.fullmatch(value):
        raise PydanticCustomError("format", "a timestamp is RFC 3339 with an offset")
    return value


def _in_range(value: datetime) -> datetime:
    """The time as given, once it is known to convert to UTC (`in_utc`)."""
    if in_utc(value) is None:
        raise PydanticCustomError("out_of_range", OUT_OF_RANGE)
    return value


InRange = Annotated[AwareDatetime, AfterValidator(_in_range)]
"""An aware time that converts to UTC: `out_of_range` otherwise. Its text is not checked."""

Timestamp = Annotated[AwareDatetime, BeforeValidator(_rfc3339_text), AfterValidator(_in_range)]
"""A runner's timestamp (§1.1): RFC 3339 text with an offset (`datetime_type` for anything but
a string, `format` for text that is not RFC 3339; a date the calendar does not have keeps
pydantic's reason, `datetime_from_date_parsing`), and a time in the years 1 to 9999 once in UTC
(`out_of_range`). `Timestamp | None` takes `null`; the value itself is kept as sent."""

Effort = Annotated[str, StringConstraints(pattern=r"^[a-z]{1,16}$")]
"""A reasoning effort's shape (§15.3, §15.5), as a runner offers it and a placement names it;
16 is `placement.effort`'s length. Which efforts a harness takes is the runner's list."""


def title(**kwargs: Any) -> Any:
    """A title field: 1 to 200 characters (§1.7)."""
    return Field(min_length=1, max_length=200, **kwargs)


def _plain(value: str) -> str:
    if not plain_name(value):
        raise PydanticCustomError("control_character", "a name is one line of plain text")
    return value


Name = Annotated[str, AfterValidator(_plain)]
"""A name field (a project's `name`, an agent's `display_name`, a group chat's or a
cross-project chat's `title`): `control_character`
for a character `plain_name` refuses (§1.7.1)."""


def markdown(**kwargs: Any) -> Any:
    """A Markdown body: at most 16 KiB characters (§1.7)."""
    return Field(max_length=16384, **kwargs)


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Written(Strict):
    """A body with text the hub scans for mentions (§8.6): the hub resolves them, so a
    `mentions` field from a client is `invalid` with the reason `read_only`."""

    mentions: Any = None

    @field_validator("mentions", mode="before")
    @classmethod
    def _read_only(cls, _value: Any) -> Any:
        raise PydanticCustomError("read_only", "mentions are resolved by the hub")


class GitIdentity(Strict):
    name: str = Field(min_length=1, max_length=200)
    email: str = Field(min_length=3, max_length=200)
