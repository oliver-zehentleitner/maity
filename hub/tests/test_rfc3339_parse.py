"""`clock.parse_rfc3339` at each of its callers: every caller accepts and refuses the same
written times as its own `fromisoformat(value.replace("Z", "+00:00"))` did, with the same
result. The expected outcomes were recorded by running each caller's former code over these
inputs (with `TZ=UTC`, as here: a naive time's `timestamp` and `astimezone` read the zone)."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from maity_hub import clock, github_app, ktw, placements, public_design, ticker
from maity_hub.notifications import address
from maity_hub.routes import limit
from maity_hub.routes import ticker as ticker_route

NOW = datetime(2026, 12, 13, 6, 0, tzinfo=UTC)


def _at(hour: int) -> datetime:
    return datetime(2026, 12, 13, hour, 0, tzinfo=UTC)


# Each caller, as it reads one written time; what it does with the result is part of the
# outcome (a naive time compared with an aware one is `TypeError` where the caller compares).
SITES: dict[str, Callable[[Any], Any]] = {
    # forge's merge listing and `forge.moment`, `ticker`'s other readers
    "forge": clock.parse_rfc3339_or_none,
    "github_app": github_app._expiry,
    "ktw": ktw._generated,
    "maintenance": clock.parse_rfc3339,  # `maintenance` reads its stored times with it
    "placements": lambda v: placements.clamp_since(_at(9), {"reported_at": v}, _at(18)),
    "limit": limit.parse_until,
    "ticker_route": ticker_route._since,
    "ticker": lambda v: ticker.missed_merge_too_old(v, _at(13)),
    "address": lambda v: address.held(SimpleNamespace(address_change={"requested_at": v}))
    is not None,
    "public_design": public_design.when,
}

UTC_NOON = "2026-12-13T12:00:00+00:00"
PLUS2_NOON = "2026-12-13T12:00:00+02:00"
NAIVE_NOON = "2026-12-13T12:00:00"
MIDNIGHT = "2026-12-13T00:00:00"
FORMAT = "ApiError {'until': 'format'}"
SINCE = "ApiError {'since': 'invalid'}"

# A time every caller reads (as the forge writes it, and the hub's own `clock.rfc3339`).
_UTC = {
    "forge": UTC_NOON,
    "github_app": "1797163200.0",
    "maintenance": UTC_NOON,
    "placements": UTC_NOON,
    "limit": UTC_NOON,
    "ticker_route": UTC_NOON,
    "ticker": "False",
    "address": "True",
    "public_design": "'Dec 13, 2026, 12:00 UTC'",
}
# Read by the callers without a pattern, refused by `limit` and `ktw` (theirs).
_LOOSE_UTC = {**_UTC, "ktw": "None", "limit": FORMAT}
# Noon at +02:00, in a form only the callers without a pattern read (`ticker_route` checks the
# suffix alone).
_PLUS2 = {
    "forge": PLUS2_NOON,
    "github_app": "1797156000.0",
    "ktw": "None",
    "maintenance": PLUS2_NOON,
    "placements": PLUS2_NOON,
    "limit": FORMAT,
    "ticker_route": SINCE,
    "ticker": "True",
    "address": "True",
    "public_design": "'Dec 13, 2026, 10:00 UTC'",
}
# Refused by every reader; `public_design` shows it as given.
_REFUSED = {
    "forge": "None",
    "github_app": "None",
    "ktw": "None",
    "maintenance": "ValueError",
    "placements": "ValueError",
    "limit": FORMAT,
    "ticker_route": SINCE,
    "ticker": "False",
    "address": "ValueError",
}
# A naive time: read, but refused or not comparable wherever a zone is needed.
_NAIVE = {
    "forge": NAIVE_NOON,
    "github_app": "1797163200.0",
    "ktw": "None",
    "maintenance": NAIVE_NOON,
    "placements": "TypeError",
    "limit": FORMAT,
    "ticker_route": SINCE,
    "ticker": "TypeError",
    "address": "TypeError",
    "public_design": "'Dec 13, 2026, 12:00 UTC'",
}
_NAIVE_MIDNIGHT = {
    **_NAIVE,
    "forge": MIDNIGHT,
    "github_app": "1797120000.0",
    "maintenance": MIDNIGHT,
    "public_design": "'Dec 13, 2026, 00:00 UTC'",
}


def _fraction(digits: str, micro: str, seconds: str) -> dict[str, str]:
    at = f"2026-12-13T12:00:00.{micro}+00:00"
    return {
        **_UTC,
        "forge": at,
        "github_app": seconds,
        "ktw": f"'2026-12-13T12:00:00.{digits}Z'",
        "maintenance": at,
        "placements": at,
        "limit": at,
        "ticker_route": at,
    }


EXPECTED: dict[Any, dict[str, str]] = {
    "2026-12-13T12:00:00Z": {**_UTC, "ktw": "'2026-12-13T12:00:00Z'"},
    "2026-12-13T12:00:00+00:00": {**_UTC, "ktw": "'2026-12-13T12:00:00+00:00'"},
    "2026-12-13T12:00:00-00:00": {**_UTC, "ktw": "'2026-12-13T12:00:00-00:00'"},
    "2026-12-13T12:00:00+02:00": {
        **_PLUS2,
        "ktw": "'2026-12-13T12:00:00+02:00'",
        "limit": "2026-12-13T10:00:00+00:00",
        "ticker_route": PLUS2_NOON,
    },
    # A lower-case `z`: only `limit` reads it (its pattern takes it, and it upper-cases).
    "2026-12-13T12:00:00z": {
        **_REFUSED,
        "limit": UTC_NOON,
        "public_design": "'2026-12-13T12:00:00z'",
    },
    "2026-12-13t12:00:00Z": {**_UTC, "ktw": "None"},
    NAIVE_NOON: _NAIVE,
    "2026-12-13T12:00:00.123Z": _fraction("123", "123000", "1797163200.123"),
    "2026-12-13T12:00:00.123456Z": _fraction("123456", "123456", "1797163200.123456"),
    "2026-12-13T12:00:00.5Z": _fraction("5", "500000", "1797163200.5"),
    "2026-12-13T12:00:00.1234567Z": _fraction("1234567", "123456", "1797163200.123456"),
    "2026-12-13 12:00:00Z": _LOOSE_UTC,
    "2026-12-13": _NAIVE_MIDNIGHT,
    # A `Z` that does not end a time with a clock: `fromisoformat` alone would read these
    # otherwise (it refuses `2026-12-13Z` and `2026-12-13ZZ`, and reads `2026-12-13Z12`).
    "2026-12-13Z": _NAIVE_MIDNIGHT,
    "2026-12-13ZZ": {
        **_LOOSE_UTC,
        "forge": "2026-12-13T00:00:00+00:00",
        "github_app": "1797120000.0",
        "maintenance": "2026-12-13T00:00:00+00:00",
        "placements": "2026-12-13T09:00:00+00:00",
        "ticker_route": "2026-12-13T00:00:00+00:00",
        "ticker": "True",
        "public_design": "'Dec 13, 2026, 00:00 UTC'",
    },
    "2026-12-13Z+02:00": {
        **_LOOSE_UTC,
        "forge": "2026-12-13T00:00:00+02:00",
        "github_app": "1797112800.0",
        "maintenance": "2026-12-13T00:00:00+02:00",
        "placements": "2026-12-13T09:00:00+00:00",
        "ticker_route": "2026-12-13T00:00:00+02:00",
        "ticker": "True",
        "public_design": "'Dec 12, 2026, 22:00 UTC'",
    },
    "2026-12-13Z12": {**_REFUSED, "public_design": "'2026-12-13Z12'"},
    "2026-12-13T12:00:00ZZ": {**_REFUSED, "public_design": "'2026-12-13T12:00:00ZZ'"},
    "2026-12-13T12Z": _LOOSE_UTC,
    "2026-12-13T12:00:00+0200": _PLUS2,  # the basic offset: no pattern but `limit`'s and `ktw`'s
    "20261213T120000Z": _LOOSE_UTC,
    "20261213T120000": _NAIVE,
    "2026-W50-7T12:00:00Z": _LOOSE_UTC,
    "2026-12-13T24:00:00Z": {**_REFUSED, "public_design": "'2026-12-13T24:00:00Z'"},
    "2026-12-13T12:00:00Z\n": {**_REFUSED, "public_design": "'2026-12-13T12:00:00Z\\n'"},
    # In range as written, outside the years 1 to 9999 once in UTC.
    "0001-01-01T00:00:00+02:00": {
        "forge": "0001-01-01T00:00:00+02:00",
        "github_app": "-62135604000.0",
        "ktw": "'0001-01-01T00:00:00+02:00'",
        "maintenance": "0001-01-01T00:00:00+02:00",
        "placements": "2026-12-13T09:00:00+00:00",
        "limit": "ApiError {'until': 'out_of_range'}",
        "ticker_route": "ApiError {'since': 'out_of_range'}",
        "ticker": "True",
        "address": "False",
        "public_design": "OverflowError",
    },
    "": {
        **_REFUSED,
        "placements": "2026-12-13T09:00:00+00:00",  # no previous report: no floor
        "public_design": "''",
    },
    "garbage": {**_REFUSED, "public_design": "'garbage'"},
    None: {
        "forge": "None",
        "github_app": "None",
        "ktw": "None",
        "maintenance": "AttributeError",
        "placements": "2026-12-13T09:00:00+00:00",
        "limit": "TypeError",
        "ticker_route": "None",
        "ticker": "False",
        "address": "AttributeError",
        "public_design": "'None'",
    },
}


def _outcome(site: Callable[[Any], Any], value: Any) -> str:
    try:
        found = site(value)
    except Exception as e:  # each caller's own refusal, compared by type and fields
        details = getattr(e, "details", None)
        return type(e).__name__ + (f" {details['fields']}" if details else "")
    return found.isoformat() if isinstance(found, datetime) else repr(found)


@pytest.fixture
def utc_zone(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    clock.set_source(lambda: NOW)
    yield
    clock.reset()
    monkeypatch.undo()
    time.tzset()


@pytest.mark.usefixtures("utc_zone")
@pytest.mark.parametrize("value", list(EXPECTED))
def test_each_caller_reads_a_written_time_as_before(value: Any) -> None:
    expected = EXPECTED[value]
    assert set(expected) == set(SITES)
    assert {name: _outcome(site, value) for name, site in SITES.items()} == expected


def test_the_lenient_reader_is_none_for_a_value_that_is_no_time() -> None:
    assert clock.parse_rfc3339_or_none(1797163200) is None
    assert clock.parse_rfc3339_or_none(b"2026-12-13T12:00:00Z") is None
    assert clock.parse_rfc3339_or_none("2026-12-13T12:00:00Z") == _at(12)
