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

from maity_hub import clock, jcs
from maity_hub.jourfixe import schedule as jf
from maity_hub.models import RFC3339, in_utc

SPACING = timedelta(minutes=15)  # between any two due times (§21.1)
HORIZON = timedelta(days=366)  # how far spacing and a one-off `at` look ahead
AT_SOONEST = timedelta(minutes=15)
TIMES_MAX = 24
KEYS_ONE_OFF = frozenset({"at"})
KEYS_RECURRING = frozenset({"recurrence", "times", "timezone"})
RECURRENCE_KEYS = frozenset({"freq", "interval", "weekdays", "month_day", "month_weekday"})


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


def _unknown(where: str, keys: set[Any]) -> dict[str, str]:
    """The first unknown key under `where`, named when it is plain text; a key a database or
    an answer could not carry (a NUL, a lone surrogate) is named by `where` alone."""
    key = sorted(str(k) for k in keys)[0]
    if "\x00" in key or jcs.has_lone_surrogate(key):
        return {where: "unknown"}
    return {f"{where}.{key}": "unknown"}


def _one_off_errors(value: Any, now: datetime) -> dict[str, str]:
    """`at` in strict RFC 3339 with its offset (§21.1), not any form `fromisoformat` reads."""
    if not isinstance(value, str) or not RFC3339.fullmatch(value):
        return {"schedule.at": "format"}
    try:
        at = in_utc(clock.parse_rfc3339(value))
    except ValueError:
        return {"schedule.at": "format"}
    if at is None or not now + AT_SOONEST <= at <= now + HORIZON:
        return {"schedule.at": "out_of_range"}
    return {}


def _recurrence_strict(rule: Any) -> dict[str, str]:
    """What the §20.1 rules let through but a duty keeps verbatim (§21.1): a key they do not
    name, a weekday named twice, an extra key in `month_weekday`."""
    if not isinstance(rule, dict):
        return {}
    unknown = set(rule) - RECURRENCE_KEYS
    if unknown:
        return _unknown("schedule.recurrence", unknown)
    weekdays = rule.get("weekdays")
    if (
        isinstance(weekdays, list)
        and all(isinstance(d, str) for d in weekdays)
        and len(set(weekdays)) != len(weekdays)
    ):
        return {"schedule.recurrence.weekdays": "not_distinct"}
    nth = rule.get("month_weekday")
    if isinstance(nth, dict) and set(nth) != {"ordinal", "weekday"}:
        return {"schedule.recurrence.month_weekday": "invalid"}
    return {}


def errors(schedule: Any, now: datetime) -> dict[str, str]:
    """`details.fields` for an invalid schedule: a field the §20.1 rules refuse under
    `schedule.<field>`, a bound of §21.1 under `schedule`. A schedule that passes holds no key
    and no repeat of its own, so it is stored as sent."""
    if not isinstance(schedule, dict):
        return {"schedule": "not_an_object"}
    keys = set(schedule)
    if "at" in keys:
        if keys != KEYS_ONE_OFF:
            return {"schedule": "one_of"}
        return _one_off_errors(schedule["at"], now)
    unknown = keys - KEYS_RECURRING
    if unknown:
        return _unknown("schedule", unknown)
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
    if not found:
        found.update(_recurrence_strict(schedule.get("recurrence")))
    return found


def anchor_date(schedule: dict[str, Any], anchor: datetime) -> date:
    """The day a weekly `interval` counts from: the day of the earliest due time of any of
    its `times` after the schedule was set, in its zone, as a jour fixe series counts from its
    first slot (`jourfixe.rounds.anchor_date`). Only a weekly `interval` above 1 reads it, so
    every other schedule takes the anchor's day and computes nothing."""
    if is_one_off(schedule):
        return anchor.date()
    rule = schedule["recurrence"]
    if rule.get("freq") != "weekly" or int(rule.get("interval", 1)) <= 1:
        return anchor.date()
    weekly_once = {**rule, "interval": 1}
    firsts: list[datetime] = []
    for at in schedule["times"]:  # every weekday comes within 8 days
        policy = {**_policy(schedule, at), "recurrence": weekly_once}
        firsts += jf.slots_between(policy, anchor, anchor + timedelta(days=8), anchor.date())[:1]
    zone = ZoneInfo(schedule["timezone"])
    return (min(firsts) if firsts else anchor).astimezone(zone).date()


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
    """Whether two of these due times are less than 15 minutes apart. Each duty's own list
    (`due_between`) holds an instant once: two of its times a DST gap moved together are one.
    Two duties' times on one instant are two, and too close (§21.1, "Spacing")."""
    ordered = sorted(instants)
    return any(b - a < SPACING for a, b in zip(ordered, ordered[1:], strict=False))
