"""A duty's schedule (docs/api.md §21.1): a one-off `{at}` or a recurring
`{recurrence, times, timezone}`, validated by the jour fixe's rules (§20.1) for the recurrence,
the zone and the wall clock, and the due times it describes.

A recurring duty's due times are each of its `times` on every day its recurrence names, on the
wall clock of its zone, merged and compared as instants in UTC: two that a DST gap moves onto
the same instant are one (§21.1, "Spacing")."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from maity_hub import clock
from maity_hub.jourfixe import schedule as jf

SPACING = timedelta(minutes=15)  # between any two due times (§21.1)
HORIZON = timedelta(days=366)  # how far spacing and a one-off `at` look ahead
AT_SOONEST = timedelta(minutes=15)
TIMES_MAX = 24
KEYS_ONE_OFF = frozenset({"at"})
KEYS_RECURRING = frozenset({"recurrence", "times", "timezone"})


def _policy(schedule: dict[str, Any], at: str) -> dict[str, Any]:
    """The jour fixe schedule `jf` reads for one of the duty's times."""
    return {
        **jf.DEFAULTS,
        "enabled": True,
        "recurrence": schedule.get("recurrence"),
        "time": at,
        "timezone": schedule.get("timezone"),
    }


def is_one_off(schedule: dict[str, Any]) -> bool:
    return "at" in schedule


def one_off_at(schedule: dict[str, Any]) -> datetime:
    return clock.parse_rfc3339(str(schedule["at"])).astimezone(UTC)


def errors(schedule: Any, now: datetime) -> dict[str, str]:
    """`details.fields` for an invalid schedule: a field the §20.1 rules refuse under
    `schedule.<field>`, a bound of §21.1 under `schedule`."""
    if not isinstance(schedule, dict):
        return {"schedule": "not_an_object"}
    keys = set(schedule)
    if "at" in keys:
        if keys != KEYS_ONE_OFF:
            return {"schedule": "one_of"}
        value = schedule["at"]
        try:
            at = clock.parse_rfc3339(value) if isinstance(value, str) else None
        except ValueError:
            at = None
        if at is None or at.tzinfo is None:
            return {"schedule.at": "format"}
        if not now + AT_SOONEST <= at <= now + HORIZON:
            return {"schedule.at": "out_of_range"}
        return {}
    unknown = keys - KEYS_RECURRING
    if unknown:
        return {f"schedule.{sorted(unknown)[0]}": "unknown"}
    found: dict[str, str] = {}
    times = schedule.get("times")
    if not isinstance(times, list) or not times:
        found["schedule.times"] = "required"
    elif len(times) > TIMES_MAX:
        return {"schedule": "too_many_due_times"}
    elif any(not isinstance(v, str) or not jf.TIME.fullmatch(v) for v in times):
        found["schedule.times"] = "format"
    elif len(set(times)) != len(times):
        found["schedule.times"] = "not_distinct"
    # The recurrence and the zone by the §20.1 rules; a valid time and the windows' defaults
    # stand in for the parts a duty does not have, so only its own fields can be named.
    for name, reason in jf.errors(_policy(schedule, "00:00"), "schedule.").items():
        found.setdefault(name, reason)
    return found


def anchor_date(schedule: dict[str, Any], anchor: datetime) -> date:
    """The day a weekly `interval` counts from: the first due day after the schedule was set,
    in its zone, as a jour fixe series counts (`jourfixe.rounds.anchor_date`)."""
    if is_one_off(schedule):
        return anchor.date()
    rule = schedule["recurrence"]
    weekly_once = {**_policy(schedule, schedule["times"][0]), "recurrence": {**rule, "interval": 1}}
    first = jf.next_slot(weekly_once, anchor, anchor.date())
    zone = ZoneInfo(schedule["timezone"])
    return (first or anchor).astimezone(zone).date()


def due_between(
    schedule: dict[str, Any], after: datetime, until: datetime, anchor: datetime
) -> list[datetime]:
    """Every due time in (`after`, `until`], in UTC, oldest first, each instant once."""
    if is_one_off(schedule):
        at = one_off_at(schedule)
        return [at] if after < at <= until else []
    day = anchor_date(schedule, anchor)
    found: set[datetime] = set()
    for at in schedule["times"]:
        found.update(jf.slots_between(_policy(schedule, at), after, until, day))
    return sorted(found)


def next_due(
    schedule: dict[str, Any], after: datetime, anchor: datetime, count: int = 1
) -> list[datetime]:
    """The first `count` due times after `after`, within `HORIZON`; a week is looked at
    first, so a busy duty does not compute a year for one due time."""
    for span in (timedelta(days=8), HORIZON):
        found = due_between(schedule, after, after + span, anchor)
        if len(found) >= count:
            return found[:count]
    return found[:count]


def per_day(schedule: dict[str, Any]) -> int:
    """How many due times a day the duty counts toward the 48 of §21.1: its `times`, or 1."""
    return 1 if is_one_off(schedule) else len(schedule["times"])


def too_close(instants: list[datetime]) -> bool:
    """Whether two of these due times, sorted and each once, are less than 15 minutes apart."""
    ordered = sorted(set(instants))
    return any(b - a < SPACING for a, b in zip(ordered, ordered[1:], strict=False))
