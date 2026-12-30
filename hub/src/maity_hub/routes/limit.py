"""`POST /me/limit`: a member declares that it is out until a time (docs/api.md §6.12)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import Field
from sqlalchemy import Connection, select

from maity_hub import attached, availability, clock, idempotency, namespace
from maity_hub import tables as t
from maity_hub.auth.caller import Caller
from maity_hub.deps import AnyCaller, engine_of
from maity_hub.errors import invalid
from maity_hub.models import OUT_OF_RANGE, RFC3339, Strict, in_utc
from maity_hub.routes.me import human_body
from maity_hub.routes.members import members_outcome

router = APIRouter()


class LimitIn(Strict):
    until: str | None = Field(max_length=64)
    harness: str | None = Field(default=None, max_length=200)
    reason: str | None = Field(default=None, max_length=availability.REASON_MAX)
    show_reason_in: list[str] | None = Field(default=None, max_length=200)
    # An agent instance's project (§6.12); without it, every attachment that is not isolated.
    project: str | None = Field(default=None, max_length=attached.PROJECT_MAX)


def parse_until(text: str) -> datetime:
    """`until` as an aware UTC moment, `invalid` with `format`, `out_of_range` (outside the
    years 1 to 9999 once in UTC, `models.in_utc`), `past` or `too_far`."""
    if not RFC3339.fullmatch(text):
        raise invalid({"until": "format"}, "until must be RFC 3339 with an offset")
    try:
        # Upper-cased: the pattern takes a lower-case `t` and `z` (RFC 3339 §5.6), and
        # `fromisoformat` reads no lower-case `z`.
        written = clock.parse_rfc3339(text.upper())
    except ValueError:
        raise invalid({"until": "format"}, "until must be RFC 3339 with an offset") from None
    moment = in_utc(written)
    if moment is None:
        raise invalid({"until": "out_of_range"}, OUT_OF_RANGE)
    now = clock.now()
    if moment <= now:
        raise invalid({"until": "past"})
    if moment > now + availability.LIMIT_AHEAD:
        raise invalid({"until": "too_far"}, "a limit ends within 7 days")
    return moment


@router.post("/me/limit")
def post_limit(body: LimitIn, request: Request, caller: AnyCaller) -> JSONResponse:
    given = body.model_fields_set

    def action(conn: Connection) -> idempotency.Outcome:
        until = parse_until(body.until) if body.until is not None else None
        if caller.kind == "human":
            return _human(conn, caller, until, body, given)
        return _agent(conn, caller, until, body, given)

    return idempotency.run(engine_of(request), request, caller, action)


def _agent(
    conn: Connection, caller: Caller, until: datetime | None, body: LimitIn, given: set[str]
) -> idempotency.Outcome:
    if "show_reason_in" in given:
        # An agent's reason is shown as sent anyway (§6.12).
        raise invalid({"show_reason_in": "humans_only"})
    # The project named, else every attachment that is not isolated, all or nothing (§6.12,
    # following `PATCH /me`, §5.3 "Per project").

    def one(here: Caller, attachment: Any) -> int:
        row = conn.execute(
            select(t.membership).where(t.membership.c.id == attachment.membership_id)
        ).one()
        actor = here.actor(row.id)
        if until is None:
            # Any `until: null` recomputes the runner's limit (§6.12): while every placement
            # is still rate-limited, clearing leaves the agent limited by the runner.
            availability.clear_agent_limit(conn, row, actor)
        else:
            availability.set_agent_limit(
                conn,
                row,
                until,
                source="self",
                harness=body.harness or caller.harness,
                reason=body.reason,
                placement_id=None,
                actor=actor,
            )
        return int(row.id)

    ids, single = attached.per_attachment(conn, caller, body.project, one)
    return members_outcome(conn, caller.credential_id or "", ids, single)


def _human(
    conn: Connection, caller: Caller, until: datetime | None, body: LimitIn, given: set[str]
) -> idempotency.Outcome:
    if "harness" in given:
        raise invalid({"harness": "agents_only"})
    if "project" in given:  # an agent instance's projects (§6.12)
        raise invalid({"project": "agents_only"})
    assert caller.human_id is not None
    # Full names (§6.25), each a project the caller is a member of.
    slugs = list(dict.fromkeys(body.show_reason_in or []))
    if slugs:
        mine = set(
            namespace.full_names(
                conn,
                conn.execute(
                    select(t.membership.c.project_id).where(
                        t.membership.c.human_id == caller.human_id,
                        t.membership.c.active.is_(True),
                    )
                ).scalars(),
            ).values()
        )
        if any(slug not in mine for slug in slugs):
            raise invalid({"show_reason_in": "not_a_member"})
    availability.set_human_limit(
        conn,
        caller.human_id,
        until,
        reason=body.reason,
        show_reason_in=slugs,
        actor_of=caller.actor,
    )
    return idempotency.Outcome(200, "me", caller.human_id, human_body(conn, caller.human_id))


idempotency.register("me", idempotency.plain(human_body), idempotency.is_caller)
