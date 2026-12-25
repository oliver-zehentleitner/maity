"""`GET /projects/{owner}/{slug}/pulls/{number}/approved-head` (docs/api.md §11.7)."""

from __future__ import annotations

import re

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from maity_hub import access, approved_head, db, own_approvals
from maity_hub.access import membership
from maity_hub.deps import AnyCaller, engine_of
from maity_hub.errors import invalid, not_found
from maity_hub.namespace import ProjectRoute

router = APIRouter(route_class=ProjectRoute)

# A pull request's number as it is written: decimal digits, no sign and no leading zero.
NUMBER = re.compile(r"[1-9][0-9]{0,9}")


@router.get("/projects/{owner}/{slug}/pulls/{number}/approved-head")
def read_approved_head(slug: str, number: str, request: Request, caller: AnyCaller) -> JSONResponse:
    """Which head of the pull request is approved (§2.3, "Approved head"), for whoever merges
    it by its number. Members only: an agent with trust `outside` and an outsider get
    `not_found` before this runs (`access.OUTSIDE_AGENT_READS`, `access.OUTSIDE_READS`, both
    closed lists), and here again, since the answer names who approved and what the hub
    observed. The number is taken as text, so that it is judged after the caller: nobody from
    outside learns from an `invalid` that the route is there.

    The whole read is one snapshot that only reads (`db.read_snapshot`): the membership, the
    policy, the cards, the review results, which the count reads in two statements, their
    authors' standing and the stored read of the pull request are of one moment. At the server
    engines' READ COMMITTED each statement would see its own, and the answer could count an
    approval withdrawn before another was given: two that never stood together. On SQLite
    it stays a read-only transaction, which holds up no writer."""
    with db.read_snapshot(engine_of(request)) as conn:
        mine = membership(conn, caller, slug)
        if access.reads_from_outside(mine):
            raise not_found()
        mine.require("project:read")
        pr = own_approvals.pr_in_range(int(number)) if NUMBER.fullmatch(number) else None
        if pr is None:
            raise invalid({"number": "out_of_range"}, "a pull request's number is 1 to 2147483647")
        return JSONResponse(approved_head.of_pull_request(conn, mine.project, pr))
