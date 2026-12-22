"""A human's first steps (docs/api.md §5.1 "First steps"): where the dashboard's guided first
steps stand, so that another device or a later sign-in goes on where the person left.

The hub keeps the state and judges nothing: it never checks that a step is done. The dashboard
reads that from the project, its members, runners, cards and reports. One JSON object on the
human's row (`human.first_steps`), NULL until the person starts or dismisses them."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Any

from sqlalchemy import Connection

from maity_hub import clock, start_tabs
from maity_hub.errors import invalid

# The five steps, in order (docs/getting-started.md).
STEPS = ("project", "repository", "agent", "card", "review")
# What a `PATCH /me` `first_steps` object may name; each is merged on its own.
FIELDS = ("project", "step", "skipped", "dismissed", "completed")


def visible(stored: dict[str, Any] | None, current: Iterable[str]) -> dict[str, Any] | None:
    """The state as `GET /me` shows it: a project the human is no member of now reads as
    `null`; `null` stays `null`."""
    if stored is None:
        return None
    shown = dict(stored)
    if shown.get("project") is not None and shown["project"] not in set(current):
        shown["project"] = None
    return shown


def written(
    conn: Connection, human_id: str, stored: dict[str, Any] | None, given: Any, now: datetime
) -> dict[str, Any] | None:
    """`PATCH /me`'s `first_steps`: `null` goes back to not started, an object is merged key
    by key into the state (a fresh one when there is none). Every accepted write sets
    `updated_at`; a refusal changes nothing."""
    if given is None:
        return None
    if not isinstance(given, dict):
        raise invalid({"first_steps": "dict_type"})
    for key in given:
        if key not in FIELDS:
            raise invalid({f"first_steps.{key}": "extra_forbidden"})
    # A stored project is checked against the memberships only when this write keeps it.
    kept = stored.get("project") if stored is not None and "project" not in given else None
    if kept is not None:
        stored = visible(stored, start_tabs.memberships(conn, human_id, [kept]))
    state = (
        dict(stored)
        if stored is not None
        else {
            "project": None,
            "step": STEPS[0],
            "skipped": [],
            "dismissed_at": None,
            "completed_at": None,
        }
    )
    if "project" in given:
        project = given["project"]
        if project is not None:
            if not isinstance(project, str):
                raise invalid({"first_steps.project": "string_type"})
            if project not in start_tabs.memberships(conn, human_id, [project]):
                raise invalid({"first_steps.project": "not_a_member"})
        state["project"] = project
    if "step" in given:
        if given["step"] not in STEPS:
            raise invalid({"first_steps.step": "unknown"})
        state["step"] = given["step"]
    if "skipped" in given:
        skipped = given["skipped"]
        if not isinstance(skipped, list):
            raise invalid({"first_steps.skipped": "list_type"})
        if any(entry not in STEPS for entry in skipped):
            raise invalid({"first_steps.skipped": "unknown"})
        if len(set(skipped)) != len(skipped):
            raise invalid({"first_steps.skipped": "duplicate"})
        state["skipped"] = list(skipped)
    for flag in ("dismissed", "completed"):
        if flag in given:
            value = given[flag]
            if not isinstance(value, bool):
                raise invalid({f"first_steps.{flag}": "bool_type"})
            # `true` keeps an earlier time, as the experiment notice does; `false` clears it.
            at = f"{flag}_at"
            state[at] = (state[at] or clock.rfc3339(now)) if value else None
    state["updated_at"] = clock.rfc3339(now)
    return state
