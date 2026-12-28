"""Cards, claims and leases, checkpoints and completion reports (docs/api.md §6.4–§6.6)."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any, Literal

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from pydantic import Field, field_validator
from pydantic_core import PydanticCustomError
from sqlalchemy import Connection, and_, case, false, insert, or_, select, update
from sqlalchemy.exc import IntegrityError

from maity_hub import (
    access,
    approved_head,
    availability,
    card_events,
    card_search,
    card_watches,
    cards,
    claim_requests,
    clock,
    contract_text,
    cover,
    delivered,
    events,
    idempotency,
    instances,
    line,
    mentions,
    merged,
    moderation,
    namespace,
    outsiders,
    own_approvals,
    paging,
    policy,
    project_roles,
    ranks,
    releases,
    review_wake,
    seats,
    takeovers,
    ticker,
    vendors,
)
from maity_hub import tables as t
from maity_hub.access import Membership, member_row, membership
from maity_hub.areas import area_ok
from maity_hub.auth.caller import Caller
from maity_hub.board import history
from maity_hub.board import links as card_links

# Its own home is `card_events`; the modules that read it from here keep doing so.
from maity_hub.card_events import audience as audience
from maity_hub.db import read_transaction
from maity_hub.deps import AnyCaller, HumanCaller, engine_of, reader_of, settings_of
from maity_hub.errors import ApiError, forbidden, humans_only, invalid, not_found, require_open
from maity_hub.events import Actor, emit, lock_project
from maity_hub.forge import Forge
from maity_hub.ids import new_id
from maity_hub.member_views import human_paused, paused
from maity_hub.models import OUT_OF_RANGE, Strict, Written, in_utc, markdown, title
from maity_hub.namespace import ProjectRoute
from maity_hub.policy import REASON_STATES, keep_the_why_effective
from maity_hub.principals import principal_id
from maity_hub.scopes import OUTSIDE, in_admin_team, role_tokens
from maity_hub.task_views import task_view, task_views

router = APIRouter(route_class=ProjectRoute)

SHA = re.compile(r"[0-9a-f]{7,64}")
FULL_SHA = re.compile(r"[0-9a-f]{40}")  # a report's heads are compared whole
PAGE_DEFAULT, PAGE_MAX = 50, 200


class ReleaseIn(Strict):
    version: str = Field(min_length=1, max_length=64)


class ContractIn(Strict):
    arbiter: str | None = None
    watchers: list[str] = Field(default_factory=list, max_length=50)
    path: str = contract_text.DEFAULT_PATH  # where the contract's text lives (§6.8)
    section: str | None = None


class TypedPullRequestIn(Strict):
    number: int = Field(ge=1, le=2**31)
    state: Literal["open", "merged", "closed"] | None = None


class ChecklistItemIn(Strict):
    id: str | None = Field(default=None, max_length=32)
    text: str = title()


class ReleasePatchIn(Strict):
    pull_requests_typed: list[TypedPullRequestIn] | None = Field(default=None, max_length=100)
    checklist: list[ChecklistItemIn] | None = Field(default=None, max_length=50)


class ContractPatchIn(Strict):
    state: Literal["proposed", "final"] | None = None
    watchers: list[str] | None = Field(default=None, max_length=50)
    path: str | None = None
    section: str | None = None  # null clears it


class ChecklistTickIn(Strict):
    done: bool


class TaskCreate(Written):
    title: str = title()
    body: str | None = markdown(default=None)
    kind: str = "task"
    label: str | None = None
    needs: str | None = None
    # §6.4: a boolean, checked by hand after the trust (`_open_to_outsiders`), so that a
    # caller with trust `outside` is refused whatever the value.
    open_to_outsiders: Any = None
    area: str | None = None
    status: str = "open"
    assigned_to: str | None = None
    depends_on: list[str] = Field(default_factory=list, max_length=100)
    ships_with: list[str] = Field(default_factory=list, max_length=100)
    parent: str | None = Field(default=None, max_length=40)
    related: list[str] = Field(default_factory=list, max_length=100)
    ktw_ref: str | None = Field(default=None, max_length=255)
    release: ReleaseIn | None = None
    contract: ContractIn | None = None
    links: list[card_links.LinkIn] = Field(default_factory=list, max_length=20)  # §6.13
    reason: str | None = markdown(default=None)


class TaskPatch(Written):
    title: str | None = title(default=None)
    body: str | None = markdown(default=None)
    label: str | None = None
    needs: str | None = None
    open_to_outsiders: Any = None  # §6.4, as on `TaskCreate`
    area: str | None = None
    status: str | None = None
    approve: Literal["review", "test"] | None = None  # §6.4, under `reviewer_and_tester`
    approvals: Any = None  # the hub's alone
    # §6.4 "The override": the reason, checked by hand after the caller, so that an agent
    # and a human without `project:admin` are refused whatever the value.
    head_override: Any = None
    depends_on: list[str] | None = Field(default=None, max_length=100)
    ships_with: list[str] | None = Field(default=None, max_length=100)
    parent: str | None = Field(default=None, max_length=40)
    related: list[str] | None = Field(default=None, max_length=100)
    ktw_ref: str | None = Field(default=None, max_length=255)
    assigned_to: str | None = None
    release: ReleasePatchIn | None = None
    contract: ContractPatchIn | None = None

    @field_validator("approvals", mode="before")
    @classmethod
    def _approvals_read_only(cls, _value: Any) -> Any:
        raise PydanticCustomError("read_only", "the hub sets the approvals")


class ClaimIn(Strict):
    holder: str | None = None
    reason: str | None = markdown(default=None)


class AssignIn(Strict):
    assignee: str
    instance: str | None = Field(default=None, max_length=5)  # sets assigned_instance (§6.18)


class CheckpointIn(Strict):
    last_step: str = markdown(min_length=1)
    next_step: str = markdown(min_length=1)
    branch: str | None = Field(default=None, max_length=255)
    head: str | None = Field(default=None, max_length=64)


class PullRequestIn(Strict):
    number: int = Field(ge=1)
    url: str = Field(min_length=1, max_length=255)
    head: str = Field(max_length=64)
    state: Literal["open", "merged", "closed"]


class ReportIn(Written):
    summary: str = markdown(min_length=1)
    head: str | None = Field(default=None, max_length=64)
    branch: str | None = Field(default=None, min_length=1, max_length=255)
    upstream: str | None = Field(default=None, max_length=255)
    remote_head: str | None = Field(default=None, max_length=64)
    pr: PullRequestIn | None = None
    pr_status: Literal["found", "none", "unknown"]
    pr_unknown_reason: str | None = Field(default=None, max_length=1000)
    # False for a result that is not code: a review, a draft, a decision (§6.6).
    code: bool = True
    done: bool = False
    # §6.23: validated in code, pydantic's error types are not the contract's reasons.
    why: Any = None


def load_task(conn: Connection, card_id: str, request: Request) -> dict[str, Any]:
    """The card for a replayed write, with the replaying caller's own `watching`."""
    card = _card(conn, card_id)
    caller = getattr(request.state, "caller", None)
    viewer = None
    if caller is not None:
        slug = namespace.name_of(conn, card.project_id)
        viewer = membership(conn, caller, slug)
    return task_view(conn, card, reader_of(request), viewer)


idempotency.register("task", load_task, idempotency.in_project(idempotency.column_of(t.card)))


def load_claim_request(conn: Connection, request_id: str, request: Request) -> dict[str, Any]:
    """An outsider's claim that filed a claim request, replayed (§6.5, §1.5): the card as
    `load_task` gives it (`not_found` for a card the caller no longer reads) and the request
    as it stands now, the `202`'s two parts."""
    row = conn.execute(select(t.claim_request).where(t.claim_request.c.id == request_id)).one()
    return {
        **load_task(conn, row.task_id, request),
        "claim_request": claim_requests.view(conn, row),
    }


idempotency.register(
    "claim_request",
    load_claim_request,
    idempotency.in_project(idempotency.column_of(t.claim_request)),
)


def locked_membership(conn: Connection, mine: Membership) -> Membership:
    """The caller's membership with the project row and its own row as read under the
    project lock. A role change takes the same lock (`members._check_no_cards_for_expert`),
    so a scope checked on what this returns holds until the write commits (§2.3 "The
    expert"); one checked before it may be stale."""
    project = lock_project(conn, mine.project.id)
    row = conn.execute(
        select(t.membership).where(t.membership.c.id == mine.id, t.membership.c.active.is_(True))
    ).first()
    if row is None:  # the membership ended meanwhile
        raise not_found()
    return replace(mine, project=project, row=row)


def _member_id(conn: Connection, mine: Membership, principal: str, field: str) -> int:
    """An active member's membership id; anyone else is `invalid` (§6.4)."""
    try:
        membership_id: int = member_row(conn, mine.project.id, principal).id
    except ApiError:
        raise invalid({field: "not_a_member"}) from None
    return membership_id


def _target_id(
    conn: Connection, mine: Membership, principal: str, field: str, *, arbiter: bool = False
) -> int:
    """`_member_id` for a member a card names as its assignee, holder or arbiter: never a
    guest, which is no target (§2.3 "Guest"), and never an expert as the one who works the
    card, since it takes no cards (§2.3 "The expert"); an expert may arbitrate."""
    try:
        row = member_row(conn, mine.project.id, principal)
    except ApiError:
        raise invalid({field: "not_a_member"}) from None
    if row.trust == "guest":
        raise invalid({field: "guest"}, "a guest is never a target")
    if row.role == "expert" and not arbiter:
        raise invalid({field: "expert"}, "an expert takes no cards")
    membership_id: int = row.id
    return membership_id


def _line_lead(mine: Membership) -> bool:
    return not mine.may("tasks:admin") and mine.may("line:lead")


def _require_assigner(conn: Connection, mine: Membership, *touched: int | None) -> None:
    """`tasks:admin`, or `line:lead` with every member the move touches the caller or in
    its reach (`not_in_line` otherwise, §2.3 "The manager"). The caller holds the
    project lock, so the reach is the one the write lands on."""
    if _line_lead(mine):
        line.require_reach(conn, mine, *touched)
        return
    mine.require("tasks:admin")


def _card(conn: Connection, card_id: str) -> Any:
    return conn.execute(select(t.card).where(t.card.c.id == card_id)).one()


def project_card(conn: Connection, mine: Membership | access.OutsideReader, card_id: str) -> Any:
    query = select(t.card).where(t.card.c.id == card_id, t.card.c.project_id == mine.project.id)
    if access.reads_from_outside(mine):
        from maity_hub import public_cards  # the public pages' modules, as `access` reads them

        # A not-done `security` card or one under a hold, as on the Board, or a release card
        # (§2.3), decided in
        # the statement that reads the row (`public_cards.outside_clause`). Also the card a
        # write of an agent with trust `outside` reads first: `not_found` for it as well.
        query = query.where(public_cards.outside_clause())
    row = conn.execute(query).first()
    if row is None:
        raise not_found()
    return row


def of_read_card(query: Any, mine: Membership | access.OutsideReader, card_id: Any) -> Any:
    """`query`, of what belongs to the card the column `card_id` names (its history, its
    notes), for `mine`: for an outsider it reads nothing once the card is one the outsider
    does not read, decided in that statement (`public_cards.outside_card`), not only when
    `project_card` read the card before it (READ COMMITTED)."""
    if not access.reads_from_outside(mine):
        return query
    from maity_hub import public_cards  # the public pages' modules, as `access` reads them

    return query.where(public_cards.outside_card(card_id))


def _member(row: Any) -> list[str]:
    return [f"member:{row}"] if row else []


def _new_release(conn: Connection, mine: Membership, body: ReleaseIn | None) -> dict[str, Any]:
    """Columns of a new release card (§6.7): one version per project, one in flight."""
    mine.require("releases:write")
    if body is None:
        raise invalid({"release.version": "required"})
    if not releases.valid_version(body.version):
        raise invalid({"release.version": "not_a_version"})
    taken = conn.execute(
        select(t.card.c.id).where(
            t.card.c.project_id == mine.project.id, t.card.c.release_version == body.version
        )
    ).first()
    if taken is not None:
        raise ApiError(
            409, "version_exists", f"a release {body.version} exists", {"release": taken.id}
        )
    open_release = releases.open_release(conn, mine.project.id)
    if open_release is not None:
        raise ApiError(
            409,
            "release_in_flight",
            "another release is open; close or cancel it first",
            {"release": open_release.id},
        )
    checklist = releases.seed_checklist((mine.project.settings or {}).get("release_checklist", []))
    return {
        "release_version": body.version,
        "release_in_flight": True,
        "release_data": {
            "version": body.version,
            "pull_requests_typed": [],
            "checklist": checklist,
            "next_item": len(checklist) + 1,
            "ready_announced": False,
        },
    }


def _release_conflict(error: IntegrityError, body: ReleaseIn | None) -> Exception:
    text = str(error.orig)
    version = body.version if body else None
    if "release_in_flight" in text:
        return ApiError(
            409, "release_in_flight", "another release is open; close or cancel it first"
        )
    if "release_version" in text:
        return ApiError(409, "version_exists", f"a release {version} exists")
    return error


def _new_contract(conn: Connection, mine: Membership, body: ContractIn) -> dict[str, Any]:
    policy_arbiter = seats.routed_arbiter(conn, mine.project)  # an isolated seat is routed past
    arbiter = body.arbiter or policy_arbiter
    if arbiter != policy_arbiter:
        mine.require("tasks:admin")  # naming another arbiter than the policy's (§6.8)
    if arbiter != "trust:admin":
        _target_id(conn, mine, arbiter, "contract.arbiter", arbiter=True)
    watchers = _watchers(conn, mine, body.watchers)
    _check_contract_place(body.path, body.section)
    return {
        "arbiter": arbiter,
        "state": "proposed",
        "watchers": watchers,
        "path": body.path,
        "section": body.section,
    }


def _check_contract_place(path: str | None, section: str | None) -> None:
    """`path` repository-relative, `section` one heading number (§6.8)."""
    errors: dict[str, str] = {}
    if path is not None and (reason := contract_text.path_error(path)):
        errors["contract.path"] = reason
    if section is not None and (reason := contract_text.section_error(section)):
        errors["contract.section"] = reason
    if errors:
        raise invalid(errors)


def _is_arbiter(conn: Connection, mine: Membership, contract: dict[str, Any]) -> bool:
    # A card naming an isolated agent is arbitrated by the seat's default (§6.2).
    arbiter = contract.get("arbiter")
    if arbiter is not None:
        arbiter = seats.routed_arbiter(conn, mine.project, arbiter)
    if arbiter == "trust:admin":
        return in_admin_team(mine.trust, mine.role)
    return bool(arbiter == mine.principal_id)


def _refuse_paused(conn: Connection, membership_id: int, instance: str | None = None) -> None:
    """A member a human paused takes no new work: no claims, no new cards (§5.3); nor
    does an instance a human paused, while its siblings carry on. An agent's own pause
    is a declaration and refuses nothing."""
    row = conn.execute(select(t.membership).where(t.membership.c.id == membership_id)).one()
    suspension = moderation.suspension_of(conn, row)
    if suspension is not None:  # a suspended account's memberships act as paused (§16.8)
        raise ApiError(
            409,
            "paused",
            "this member's account is suspended; it takes no new work",
            {"paused": suspension},
        )
    if human_paused(row):
        raise ApiError(
            409,
            "paused",
            "this member is paused; it takes no new work until the pause is lifted",
            {"paused": paused(row)},
        )
    if instance is None:
        return
    held = conn.execute(
        instances.credential_rows().where(
            t.instance_attachment.c.membership_id == membership_id,
            t.credential.c.instance == instance,
        )
    ).first()
    if held is not None and instances.human_paused(row, held):
        raise ApiError(
            409,
            "paused",
            "this instance is paused; it takes no new work until the pause is lifted",
            {"paused": instances.paused_view(held), "instance": instance},
        )


def _refuse_closed_release(card: Any) -> None:
    """A closed release is the record of what shipped (§6.7)."""
    if card.kind == "release" and card.status in cards.CLOSED:
        raise cards.invalid_transition(card.status, card.status)


def _refuse_unready(conn: Connection, card: Any, fg: Forge, release_data: Any = None) -> None:
    """`release_not_ready`, judged on the card as it will be stored."""
    if card.kind != "release":
        return
    if release_data is not None:
        card = SimpleNamespace(**{**card._mapping, "release_data": release_data})
    readiness = releases.release_view(conn, card, fg)["readiness"]
    if not readiness["ready"]:
        raise ApiError(
            409,
            "release_not_ready",
            "the release is not ready; see details.blocking",
            {"blocking": readiness["blocking"]},
        )


def _patched_release(mine: Membership, card: Any, body: ReleasePatchIn) -> dict[str, Any]:
    if card.kind != "release":
        raise invalid({"release": "releases_only"})
    mine.require("releases:write")
    _refuse_closed_release(card)
    data = dict(card.release_data or {})
    if body.pull_requests_typed is not None:
        typed: dict[int, dict[str, Any]] = {}
        for pr in body.pull_requests_typed:
            typed[pr.number] = {"number": pr.number, "state": pr.state}
        data["pull_requests_typed"] = [typed[n] for n in sorted(typed)]
    if body.checklist is not None:
        # The list replaces the old one; an item keeps its tick when its id is given.
        old = {item["id"]: item for item in data.get("checklist", [])}
        # A counter, never max+1: a removed id is not given out again.
        next_number = int(data["next_item"])
        checklist = []
        for item in body.checklist:
            if item.id is not None:
                if item.id not in old:
                    raise invalid({"release.checklist": f"unknown_item:{item.id}"})
                checklist.append({**old[item.id], "text": item.text})
            else:
                checklist.append(releases.checklist_item(next_number, item.text))
                next_number += 1
        if len({item["id"] for item in checklist}) != len(checklist):
            raise invalid({"release.checklist": "duplicate_id"})
        data["checklist"], data["next_item"] = checklist, next_number
    return data


def _patched_contract(
    conn: Connection, mine: Membership, card: Any, body: ContractPatchIn
) -> dict[str, Any]:
    if card.kind != "contract":
        raise invalid({"contract": "contracts_only"})
    contract = dict(card.contract or {})
    if body.state is not None and body.state != contract.get("state"):
        if not (_is_arbiter(conn, mine, contract) or mine.may("tasks:admin")):
            raise forbidden("tasks:admin", "only the arbiter moves a contract's state")
        contract["state"] = body.state
    if body.watchers is not None:
        contract["watchers"] = _watchers(conn, mine, body.watchers)
    given = body.model_fields_set
    if "path" in given and body.path is None:
        raise invalid({"contract.path": "not_a_path"})
    _check_contract_place(body.path, body.section)
    if body.path is not None:
        contract["path"] = body.path
    if "section" in given:
        contract["section"] = body.section
    return contract


def _check_area(area: str | None) -> None:
    if area is not None and not area_ok(area):
        raise invalid({"area": "invalid_path"})


def _revision(card: Any) -> int | None:
    revision: int | None = (card.report or {}).get("revision")
    return revision


def _signatures(
    conn: Connection, mine: Membership, card: Any, body: TaskPatch
) -> dict[str, Any] | None:
    """The signatures after a `review→done` under `reviewer_and_tester`, else None."""
    if not (card.status == "review" and body.status == "done"):
        return None
    if not cards.two_signatures(mine.project):
        return None
    return cards.sign(conn, mine, card, body.approve, _revision(card))


def _check_label(label: str | None) -> None:
    if label is not None and label not in cards.LABELS:
        raise invalid({"label": "unknown"})


def _open_to_outsiders(mine: Membership, given: set[str], value: Any) -> bool | None:
    """`open_to_outsiders` of a `POST …/tasks` or `PATCH …/tasks/{id}` body (§6.4): None when
    the body does not name it. A caller with trust `outside` never sets it: a body that names
    it, whatever the value, is `forbidden` `outside_trust`, before anything is written, so no
    outsider opens cards to outsiders (§2.3 "Outside"). Otherwise a value that is not a
    boolean is `invalid`."""
    if "open_to_outsiders" not in given:
        return None
    if mine.trust == OUTSIDE:
        raise ApiError(
            403,
            "forbidden",
            "a card is opened to outsiders by the project's own members",
            {"reason": "outside_trust"},
        )
    if not isinstance(value, bool):
        raise invalid({"open_to_outsiders": "bool_type"})
    return value


def _refuse_outside_assignment(mine: Membership, given: set[str]) -> None:
    """`assigned_to` in a `POST …/tasks` or `PATCH …/tasks/{id}` body of a caller with trust
    `outside` (§2.3 "What it writes"): `forbidden` `outside_trust` with `field: assigned_to`,
    whatever the value, `null` included, before the member it names is looked up, as
    `open_to_outsiders` is refused. It assigns nobody (it holds neither `tasks:admin` nor
    `line:lead`), so the refusal closes no path; it only keeps the lookup from telling it
    whether a member it does not read exists."""
    if "assigned_to" in given and mine.trust == OUTSIDE:
        raise ApiError(
            403,
            "forbidden",
            "a card is assigned by the project's own members",
            {"reason": "outside_trust", "field": "assigned_to"},
        )


def _refuse_outside_release(mine: Membership, kind: str) -> None:
    """`kind: release` in a `POST …/tasks` body of a caller with trust `outside` (§2.3 "What
    it writes", §6.7): `forbidden` `outside_trust` with `field: kind`, whatever scope its role
    gives it, `releases:write` of `reviewer` and `purple-team` included. Schema-invalid bodies
    keep their 400 `invalid` first, which says nothing about the project; among schema-valid
    bodies it comes before every other check. It could never read the card it made, and a
    release takes the cards of its milestone (§6.33), which it may not see. The role's scope
    is not asked first, so the answer is the same with or without `releases:write`."""
    if kind == "release" and mine.trust == OUTSIDE:
        raise ApiError(
            403,
            "forbidden",
            "a release card is created by the project's own members",
            {"reason": "outside_trust", "field": "kind"},
        )


def _watchers(conn: Connection, mine: Membership, named: list[str]) -> list[str]:
    """A contract's `watchers` (§6.8), each an active member; for a writer with trust
    `outside`, also one the public page names, or itself, as its `to` and its mentions
    (§2.3 "What it writes"): any other is `not_a_member`, as an unknown id."""
    watchers = list(dict.fromkeys(named))
    shown: set[str] | None = None
    if access.reads_from_outside(mine) and watchers:
        from maity_hub import public_members

        listed = public_members.members(conn, mine.project.id)
        shown = {p.principal for p in listed.values() if p.shown} | {mine.principal_id}
    for watcher in watchers:
        _member_id(conn, mine, watcher, "contract.watchers")
        if shown is not None and watcher not in shown:
            raise invalid({"contract.watchers": "not_a_member"})
    return watchers


def _refuse_forge_links(mine: Membership, links: list[card_links.LinkIn]) -> None:
    """A forge link on a new card from an agent with trust `outside` (§2.3 "What it writes",
    §6.13): `forbidden` `outside_trust` with `field: links`, before anything is written. The
    probe reads a forge link's title and state with the project's own reader, which also
    reads a private repository, and the card shows them to the writer, so such a link would
    read for it what it may not read; a plain `url` link is read by nobody and passes. Its
    route of its own, `POST …/tasks/{id}/links`, is not in `access.OUTSIDE_AGENT_WRITES`."""
    if not access.reads_from_outside(mine):
        return
    if any(link.kind in card_links.FORGE_KINDS for link in links):
        raise ApiError(
            403,
            "forbidden",
            "a forge link is added by the project's own members",
            {"reason": "outside_trust", "field": "links"},
        )


def _check_needs(project: Any, needs: str | None) -> None:
    """The role a card is for (§6.4): it routes nothing, so it only has to be a role."""
    if needs is not None and needs not in (*cards.NEEDS, *project_roles.names(project)):
        raise invalid({"needs": "unknown"})


def _require_open_project(mine: Membership, reason: str | None) -> dict[str, Any]:
    """`project_closed` in archived; a reason in plan and review (§6.1)."""
    state = mine.project.state
    require_open(state)
    if state in REASON_STATES and not reason:
        raise invalid({"reason": "required"}, f"the project is in {state}: say why")
    return {"project_state": state, "reason": reason}


def _touch_partners(
    conn: Connection,
    mine: Membership,
    caller: Caller,
    partners: set[str],
    fg: Forge,
    field: str = "ships_with",
) -> None:
    """Announce mirrored edges with one batch of partner views."""
    if not partners:
        return
    conn.execute(
        update(t.card)
        .where(t.card.c.id.in_(partners))
        .values(
            updated_at=clock.now(),
            changed_by_credential=caller.credential_id,
            changed_via=caller.via,
        )
    )
    rows = conn.execute(select(t.card).where(t.card.c.id.in_(partners)).order_by(t.card.c.id)).all()
    views = {view["id"]: view for view in task_views(conn, rows, fg)}
    for partner in rows:
        partner_id = partner.id
        card_events.emit_task_updated(
            conn,
            mine.project.id,
            partner,
            {
                "id": partner_id,
                "fields": [field],
                field: views[partner_id][field],
                "history": [],  # the mirrored edge is the hub's; the edit is on the other card
                "project_state": mine.project.state,
            },
            actor=caller.actor(mine.id),
        )


def _verification(caller: Caller) -> str:
    return "signed" if caller.via == "signed" else "bearer"


def _touch_parents(conn: Connection, mine: Membership, caller: Caller, parents: set[str]) -> None:
    """Counts are computed, announced on the parent, and never card history."""
    card_events.touch_parents(
        conn,
        mine.project.state,
        sorted(parents),
        caller.actor(mine.id),
        project_id=mine.project.id,
    )


def _subtasks_proposed() -> ApiError:
    return ApiError(
        403, "forbidden", "subtasks wait for an admin to open them", {"reason": "subtasks_proposed"}
    )


# --- the board -------------------------------------------------------------------


@router.get("/projects/{owner}/{slug}/tasks")
@access.outside_read
def list_tasks(
    slug: str,
    request: Request,
    caller: AnyCaller,
    status: str = "all",
    kind: str | None = None,
    label: str | None = None,
    needs: str | None = None,
    holder: str | None = None,
    assigned_to: str | None = None,
    area: str | None = None,
    parent: str | None = None,
    closed_after: datetime | None = None,
    order: Literal["board", "updated"] = "board",
    q: str | None = Query(default=None, min_length=1, max_length=200),
    limit: int = Query(default=PAGE_DEFAULT, ge=1, le=PAGE_MAX),
    cursor: str | None = None,
) -> JSONResponse:
    fg = reader_of(request)
    with read_transaction(engine_of(request)) as conn:
        mine = access.reader(conn, caller, slug)
        mine.require("project:read")
        # Keys first: the order's columns of every card the filters let through, the full
        # rows only for the page (tsk-ybc2ma72dzvq, hub/context/persistence.md).
        query = select(*KEYS).where(t.card.c.project_id == mine.project.id)
        if access.reads_from_outside(mine):
            from maity_hub import public_cards  # the public pages' modules, as `access` reads them

            # A not-done `security` card or one under a hold is in no list an outsider reads,
            # as on the Board (§2.3), nor are the children filtered by such a card's id: here
            # for the keys, and again in the statement that reads the page's full rows
            # (`_views`) and in the one that shapes their views (`outside_views`).
            query = query.where(public_cards.outside_clause())
            if parent is not None:
                above = t.card.alias("above")
                query = query.where(
                    select(above.c.id)
                    .where(above.c.id == parent, public_cards.outside_clause(above))
                    .exists()
                )
        wanted: list[str] = []
        if status != "all":
            wanted = [s for s in status.split(",") if s]
            if any(s not in cards.STATUSES for s in wanted):
                raise invalid({"status": "unknown"})
            query = query.where(t.card.c.status.in_(wanted))
        for column, value in (
            (t.card.c.kind, kind),
            (t.card.c.label, label),
            (t.card.c.needs, needs),
            (t.card.c.area, area),
            (t.card.c.parent, parent),
        ):
            if value is not None:
                query = query.where(column == value)
        for column, member in (
            (t.card.c.claim_holder, holder),
            (t.card.c.assigned_to, assigned_to),
        ):
            if member is not None:
                try:
                    query = query.where(column == member_row(conn, mine.project.id, member).id)
                except ApiError:
                    query = query.where(false())  # not a member: holds and is assigned nothing
        if closed_after is not None:
            if closed_after.tzinfo is None:
                raise invalid({"closed_after": "needs_a_zone"})
            if in_utc(closed_after) is None:  # the column's bind would overflow (§1.1)
                raise invalid({"closed_after": "out_of_range"}, OUT_OF_RANGE)
            query = query.where(
                or_(t.card.c.closed_at.is_(None), t.card.c.closed_at > closed_after)
            )
        bound = paging.scope(
            status=status, kind=kind, label=label, needs=needs, holder=holder,
            assigned_to=assigned_to, area=area, parent=parent, closed_after=closed_after,
            order=order,
            **({"q": q} if q is not None else {}),
        )  # fmt: skip
        # Notes written in the reader's hidden windows are not searched (§6.2, §6.4).
        search = (
            card_search.Search(
                conn,
                q,
                events.outside_window_times(
                    conn, mine.project.id, mine.row, t.card_note.c.created_at
                ),
            )
            if q is not None
            else None
        )
        tag = paging.tag_of(cursor) if cursor is not None else None
        closed_only = bool(wanted) and set(wanted) <= set(cards.CLOSED)
        if order == "board" and q is None and closed_only and tag != "key":
            # Closed columns only (the board's done group, tsk-d4anfsk1e94j): their order,
            # `closed_at` newest first and then the id (ranks.board_key), is one the
            # database keeps, so it sorts and pages here instead of every card of the
            # columns being read for each page. A `key` cursor given out before this path
            # existed still goes on below.
            positions = {s: cards.STATUSES.index(s) for s in wanted}
            position = case(positions, value=t.card.c.status)
            # The id breaks ties bytewise, as Python compares it: PostgreSQL compares text
            # by its locale unless told otherwise (MySQL's tables are binary already,
            # SQLite compares bytes).
            card_id = t.card.c.id.collate("C") if conn.dialect.name == "postgresql" else t.card.c.id
            if cursor is not None:
                at_position, at_closed, at_id = paging.unclosed(cursor, bound)
                if at_closed is None:
                    within = and_(t.card.c.closed_at.is_(None), card_id > at_id)
                else:
                    within = or_(
                        t.card.c.closed_at.is_(None),
                        t.card.c.closed_at < at_closed,
                        and_(t.card.c.closed_at == at_closed, card_id > at_id),
                    )
                query = query.where(
                    or_(position > at_position, and_(position == at_position, within))
                )
            # A card without `closed_at` sorts last in its column, as in board_key, on every
            # database: PostgreSQL would put NULL first in a descending order.
            query = query.order_by(
                position, t.card.c.closed_at.is_(None), t.card.c.closed_at.desc(), card_id
            ).limit(limit + 1)
            # The page's keys; its full rows are read after them (_views).
            rows = conn.execute(query).all()
            page = rows[:limit]
            following = None
            if len(rows) > limit:
                last = page[-1]
                following = paging.closed_cursor(
                    positions[last.status], last.closed_at, last.id, bound
                )
            return JSONResponse(
                {"items": _views(conn, page, None, fg, mine), "next_cursor": following}
            )
        if order == "board":
            # The board's order (§6.4) is not one the database keeps: the keys are sorted
            # here, a project's cards at a time, and paged after the last item shown.
            def key(row: Any) -> tuple[Any, ...]:
                return ranks.board_key(cards.STATUSES, row)

            ordered = sorted(conn.execute(query).all(), key=key)
            if tag == "closed":
                ordered = _after_closed(ordered, paging.unclosed(cursor or "", bound), key)
            elif cursor is not None:
                ordered = _after(ordered, *paging.unkey(cursor, bound), key)
            taken = _take(_batches(ordered, limit), limit + 1, search)
            shown = taken[:limit]
            following = None
            if len(taken) > limit:
                last, column_at = shown[-1], key(shown[-1])[0]
                if last.status in cards.CLOSED:
                    # A closed card keeps its place: no list of what was shown is needed.
                    following = paging.closed_cursor(column_at, last.closed_at, last.id, bound)
                else:
                    in_column = [r.id for r in shown if key(r)[0] == column_at]
                    # The card after the last one shown, a hit or not: should that one
                    # leave its column, a card between it and the next hit that begins to
                    # match is then not skipped. Without a search it is the next hit.
                    at = [r.id for r in ordered].index(last.id)
                    first_not_shown = ordered[at + 1]
                    following = paging.key_cursor(
                        (last.id, key(last)),
                        (first_not_shown.id, key(first_not_shown)),
                        in_column,
                        bound,
                    )
            return JSONResponse(
                {"items": _views(conn, shown, search, fg, mine), "next_cursor": following}
            )
        if cursor is not None:
            after_at, after_id = paging.uncursor(cursor, bound)
            query = query.where(
                or_(
                    t.card.c.updated_at < after_at,
                    and_(t.card.c.updated_at == after_at, t.card.c.id < after_id),
                )
            )
        query = query.order_by(t.card.c.updated_at.desc(), t.card.c.id.desc())
        if search is None:
            taken = list(conn.execute(query.limit(limit + 1)).all())
        else:
            taken = _take(_updated_batches(conn, query, limit), limit + 1, search)
        page = taken[:limit]
        next_cursor = (
            paging.cursor(page[-1].updated_at, page[-1].id, bound) if len(taken) > limit else None
        )
        return JSONResponse(
            {"items": _views(conn, page, search, fg, mine), "next_cursor": next_cursor}
        )


# The columns the card list orders and pages by (§6.4): read for every card the filters let
# through, while the full rows are read only for the page.
KEYS = (
    t.card.c.id,
    t.card.c.status,
    t.card.c.rank,
    t.card.c.created_at,
    t.card.c.closed_at,
    t.card.c.updated_at,
)
# A search reads its cards' text this many at most per batch; the first batch is the page.
SEARCH_BATCH_MAX = 1000


def _batch_sizes(limit: int) -> Iterator[int]:
    """The page first, so a search that matches often reads no more than it shows; then
    doubling, so one that matches rarely reads the list in few statements."""
    size = limit + 1
    while True:
        yield size
        size = min(size * 2, SEARCH_BATCH_MAX)


def _batches(ordered: Sequence[Any], limit: int) -> Iterator[Sequence[Any]]:
    start = 0
    for size in _batch_sizes(limit):
        if start >= len(ordered):
            return
        yield ordered[start : start + size]
        start += size


def _updated_batches(conn: Connection, query: Any, limit: int) -> Iterator[Sequence[Any]]:
    """`order=updated` a batch of keys at a time, each after the last one read."""
    last = None
    for size in _batch_sizes(limit):
        batch = query
        if last is not None:
            batch = batch.where(
                or_(
                    t.card.c.updated_at < last.updated_at,
                    and_(t.card.c.updated_at == last.updated_at, t.card.c.id < last.id),
                )
            )
        rows = conn.execute(batch.limit(size)).all()
        if rows:
            yield rows
        if len(rows) < size:
            return
        last = rows[-1]


def _take(
    batches: Iterable[Sequence[Any]], wanted: int, search: card_search.Search | None
) -> list[Any]:
    """The first `wanted` keys, in order, of the cards that match the search."""
    taken: list[Any] = []
    for batch in batches:
        kept = None if search is None else search.keep([row.id for row in batch])
        for row in batch:
            if kept is None or row.id in kept:
                taken.append(row)
                if len(taken) == wanted:
                    return taken
    return taken


def _views(
    conn: Connection,
    keys: Sequence[Any],
    search: card_search.Search | None,
    fg: Forge,
    mine: Membership | access.OutsideReader,
) -> list[dict[str, Any]]:
    """The page's cards in full, in the order of their keys. A card gone since its key was
    read is left out, and for an outsider a card it no longer reads (§2.3): decided on the
    full rows, in the statement that reads them, not only on the keys read before (READ
    COMMITTED; `task_views` decides it once more in its last statement)."""
    if not keys:
        return []
    ids = [row.id for row in keys]
    full = select(t.card).where(t.card.c.id.in_(ids))
    if access.reads_from_outside(mine):
        from maity_hub import public_cards  # the public pages' modules, as `access` reads them

        full = full.where(public_cards.outside_clause())
    found = {row.id: row for row in conn.execute(full)}
    rows = [found[card_id] for card_id in ids if card_id in found]
    shown = task_views(conn, rows, fg, mine)
    if search is not None:
        places = search.places([row.id for row in rows])
        for item in shown:
            item["match"] = places[item["id"]]
    return shown


def _after_closed(
    ordered: list[Any],
    anchor: tuple[int, datetime | None, str],
    key: Callable[[Any], tuple[Any, ...]],
) -> list[Any]:
    """The cards after a closed card in the board's order. Its key is rebuilt from the
    cursor as ranks.board_key builds it, so the page goes on there even when that card was
    reopened meanwhile; a card closed again since sorts ahead of it, and the board's read
    of the cards changed meanwhile brings it (web/js/board.js)."""
    position, closed_at, card_id = anchor
    was = (position, -closed_at.timestamp() if closed_at is not None else 0.0, card_id)
    try:
        return [r for r in ordered if key(r) > was]
    except TypeError:  # a key of another shape: not a cursor this list gave
        raise invalid({"cursor": "invalid"}) from None


def _after(
    ordered: list[Any],
    anchor: tuple[str, tuple[Any, ...]],
    following: tuple[str, tuple[Any, ...]],
    shown: frozenset[str],
    key: Callable[[Any], tuple[Any, ...]],
) -> list[Any]:
    """The cards after the ones a page showed, never ending early while a card that did
    not move is still unshown. A move ranks unranked cards on the way and spreads a column
    out, which changes their keys but never the order of the cards that did not move. So
    the page goes on after the last card shown where it still sits in its column; else
    from the first card not shown, if it has not moved at all (same key); else from the
    top of the last card's column again, without the cards this page showed. `ordered`
    holds every card of the filters, a search's hits and the rest: a search keeps its
    place through a card that stopped matching, and finds one that began to."""
    places = {row.id: i for i, row in enumerate(ordered)}
    anchor_id, was = anchor
    at = places.get(anchor_id)
    if at is not None and key(ordered[at])[0] == was[0]:
        return ordered[at + 1 :]
    following_id, next_was = following
    at = places.get(following_id)
    if at is not None and key(ordered[at]) == next_was:
        return ordered[at:]
    try:
        return [r for r in ordered if key(r)[0] >= was[0] and r.id not in shown]
    except TypeError:  # a key of another shape: not a cursor this list gave
        raise invalid({"cursor": "invalid"}) from None


@router.get("/projects/{owner}/{slug}/tasks/{card_id}")
@access.outside_read
def get_task(slug: str, card_id: str, request: Request, caller: AnyCaller) -> JSONResponse:
    fg = reader_of(request)
    with read_transaction(engine_of(request)) as conn:
        mine = access.reader(conn, caller, slug)
        mine.require("project:read")
        views = task_views(conn, [project_card(conn, mine, card_id)], fg, mine)
        if not views:  # an outsider's card hidden since it was read (`outside_views`)
            raise not_found()
        return JSONResponse(views[0])


# A card's fields as its creation records them (§6.15).
CREATED = (
    "kind",
    "title",
    "body",
    "label",
    "needs",
    "open_to_outsiders",
    "status",
    "area",
    "assigned_to",
    "depends_on",
    "ships_with",
    "parent",
    "related",
    "ktw_ref",
    "contract",
    "links",
    "imported_from",
)


@router.post("/projects/{owner}/{slug}/tasks")
def create_task(slug: str, body: TaskCreate, request: Request, caller: AnyCaller) -> JSONResponse:
    fg = reader_of(request)
    hosts = settings_of(request).forge_hosts

    def action(conn: Connection) -> idempotency.Outcome:
        return create_card(conn, caller, slug, body, fg, hosts=hosts)

    response = idempotency.run(engine_of(request), request, caller, action)
    if body.links:
        from maity_hub.routes.board import observe_soon  # board builds on this module

        observe_soon(request, slug, response)
    return response


def _check_visible_edges(conn: Connection, mine: Membership, body: TaskCreate | TaskPatch) -> None:
    if not access.reads_from_outside(mine):
        return
    from maity_hub import public_cards

    edges = {
        "parent": [body.parent] if body.parent else [],
        "depends_on": body.depends_on or [],
        "ships_with": body.ships_with or [],
        "related": body.related or [],
    }
    referenced = {card_id for targets in edges.values() for card_id in targets}
    if not referenced:
        return
    visible = set(
        conn.scalars(
            select(t.card.c.id).where(
                t.card.c.id.in_(referenced),
                t.card.c.project_id == mine.project.id,
                public_cards.outside_clause(),
            )
        )
    )
    for field, targets in edges.items():
        if not visible.issuperset(targets):
            if field == "parent":
                raise invalid({"parent": "unknown_task"})
            raise invalid(
                {field: "unknown_task"}, "an edge names a card that is not in this project"
            )


def _edge_patch(conn: Connection, mine: Membership, card_id: str, body: TaskPatch) -> TaskPatch:
    """A replacement edits the part of each relation the caller could see in its GET."""
    if not access.reads_from_outside(mine):
        return body
    from maity_hub import public_cards

    fields = {field for field in public_cards.EDGE_FIELDS if getattr(body, field) is not None}
    if not fields:
        return body
    e = t.card_edge.c
    hidden = conn.execute(
        select(e.kind, e.to_card).where(
            e.from_card == card_id,
            e.kind.in_(fields),
            ~public_cards.outside_card(e.to_card),
        )
    )
    updated: dict[str, list[str]] = {}
    for field, target in hidden:
        if field not in updated:
            updated[field] = list(getattr(body, field))
        updated[field].append(target)
    return body.model_copy(update=updated) if updated else body


def create_card(
    conn: Connection,
    caller: Caller,
    slug: str,
    body: TaskCreate,
    fg: Forge,
    *,
    imported_from: dict[str, Any] | None = None,
    observed: dict[str, Any] | None = None,
    hosts: tuple[tuple[str, str], ...] = (),
) -> idempotency.Outcome:
    """`POST …/tasks` and the import (§6.14): one card with its links, its creation's
    history entry and `task_created`. An import passes `imported_from` and the
    observation of its one link, read before the transaction. `hosts`: the operator's read
    list, for a GitLab project's links (§17.4.1)."""
    mine = membership(conn, caller, slug)
    mine.require("tasks:write")
    # Schema-invalid bodies keep their 400 `invalid` first; before every other check of a
    # schema-valid body: never a trust-`outside` caller's release (§2.3).
    _refuse_outside_release(mine, body.kind)
    open_to_outsiders = _open_to_outsiders(mine, body.model_fields_set, body.open_to_outsiders)
    _refuse_outside_assignment(mine, body.model_fields_set)
    _refuse_forge_links(mine, body.links)
    if body.kind not in cards.KINDS:
        raise invalid({"kind": "unknown"})
    if body.kind == "setup":
        raise invalid({"kind": "hub_only"}, "only the hub creates a setup card (§6.21)")
    if body.status not in cards.CREATE_STATUSES:
        raise invalid({"status": "proposed_or_open"})
    if body.release is not None and body.kind != "release":
        raise invalid({"release": "releases_only"})
    if body.contract is not None and body.kind != "contract":
        raise invalid({"contract": "contracts_only"})
    _check_label(body.label)
    _check_area(body.area)
    mine = locked_membership(conn, mine)
    mine.require("tasks:write")  # again, on the row read under the lock
    _check_visible_edges(conn, mine, body)
    _check_needs(mine.project, body.needs)
    state = _require_open_project(mine, body.reason)
    _refuse_paused(conn, mine.id, mine.instance)  # a paused agent opens no new work
    if imported_from is not None:
        _refuse_imported_twice(conn, mine, imported_from["forge_url"])
    extra: dict[str, Any] = {}
    if body.kind == "release":
        extra = _new_release(conn, mine, body.release)
    elif body.kind == "contract":
        extra = {"contract": _new_contract(conn, mine, body.contract or ContractIn())}
    assigned: int | None
    if body.assigned_to is not None:
        assigned = _target_id(conn, mine, body.assigned_to, "assigned_to")
        _require_assigner(conn, mine, assigned)
        availability.refuse_coordinator_out(conn, mine, "new assignments")
        # Its owner assigns an outsider's agent nothing, on a new or an imported card as on
        # a `PATCH` (§6.5, "Who confirms"); no card is created.
        claim_requests.refuse_placement(
            conn,
            mine,
            conn.execute(select(t.membership).where(t.membership.c.id == assigned)).one(),
        )
    else:
        # Findings and hand-outs go to the owner of the narrowest area when that owner is
        # an agent (§6.2), and while that owner is covered to its substitute (§6.12): the
        # hub's routing, not an agent's assignment, so the coordinator gate does not apply.
        assigned = cards.routed_owner(conn, mine.project.id, body.area)
        # The card does not exist yet. Its status is what `may_take_card` needs; a new
        # card is not under a takeover.
        assigned, routed_cover = cover.routed(
            conn, assigned, SimpleNamespace(id="", status=body.status)
        )
        if routed_cover is not None:
            extra = {**extra, "cover": routed_cover}
    assigned_instance = _assigned_instance(conn, assigned)
    found = mentions.resolve(conn, mine.project.id, body.body, "body", reader=mine)
    now = clock.now()
    card_id = new_id({"release": "release", "contract": "contract"}.get(body.kind, "task"))
    status = body.status
    if (
        body.parent is not None
        and mine.project.subtasks == "proposed"
        and not mine.may("tasks:admin")
    ):
        if "status" in body.model_fields_set and status == "open":
            raise _subtasks_proposed()
        status = "proposed"
    cards.check_subtask_graph(
        conn,
        mine.project.id,
        card_id,
        kind=body.kind,
        parent=body.parent,
        depends_on=body.depends_on,
        fields={"parent"} if body.parent is not None else {"depends_on"},
    )
    try:
        # The pre-checks hold under the project lock; the constraints are the backstop.
        with conn.begin_nested():
            conn.execute(
                insert(t.card).values(
                    **extra,
                    id=card_id,
                    project_id=mine.project.id,
                    kind=body.kind,
                    title=body.title,
                    body=body.body,
                    mentions=found,
                    label=body.label,
                    needs=body.needs,
                    open_to_outsiders=bool(open_to_outsiders),
                    status=status,
                    parent=body.parent,
                    area=body.area,
                    created_by=mine.id,
                    assigned_to=assigned,
                    assigned_instance=assigned_instance,
                    ktw_ref=body.ktw_ref,
                    imported_from=imported_from,
                    changed_by_credential=caller.credential_id,
                    changed_via=caller.via,
                    created_at=now,
                    updated_at=now,
                )
            )
    except IntegrityError as error:
        raise _release_conflict(error, body.release) from None
    cards.set_depends_on(conn, card_id, body.depends_on)  # checked above
    partners = cards.set_symmetric(conn, mine.project.id, card_id, body.ships_with, "ships_with")
    _touch_partners(conn, mine, caller, partners, fg)
    related = cards.set_symmetric(conn, mine.project.id, card_id, body.related, "related")
    _touch_partners(conn, mine, caller, related, fg, "related")
    card = _card(conn, card_id)
    for link in body.links:
        card_links.add(conn, card, link, mine.project.repository_url, mine.id, hosts)
    if observed is not None:  # the import's one link, observed from the same read
        conn.execute(
            update(t.card_link).where(t.card_link.c.card_id == card_id).values(observed=observed)
        )
    view = task_view(conn, card, fg)
    # One history entry for the creation, with the card's fields as created (§6.15).
    # `open_to_outsiders` only when set: `false` is every card's default, as an unset label.
    fields = [
        name
        for name in CREATED
        if name in view and view[name] is not None and view[name] != [] and view[name] is not False
    ]
    entry = history.created(
        conn, card_id, {name: view[name] for name in fields}, caller.actor(mine.id)
    )
    seq = emit(
        conn,
        mine.project.id,
        "task_created",
        audience(conn, card),
        {
            **{k: v for k, v in view.items() if k != "body"},  # never in an event
            "fields": fields,
            "history": [entry],
            **state,
        },
        actor=caller.actor(mine.id),
        subject=("task", card_id),
    )
    history.stamp(conn, [entry], seq)
    if body.parent is not None:
        _touch_parents(conn, mine, caller, {body.parent})
    _ping(conn, mine, caller, card, found, "body", before=[])
    released = release_from_outside(conn, card_id, caller.actor(mine.id))
    # A release may be ready from the start; a new card's `ships_with` may join a group.
    releases.recheck(conn, mine.project.id, fg, written=card_id, edges=bool(body.ships_with))
    if released or access.reads_from_outside(mine):
        visible = task_views(conn, [_card(conn, card_id)], fg, mine)
        if not visible:
            return idempotency.Outcome(204, None, None, {})
        view = visible[0]
    else:
        view["watching"] = bool(card_watches.watching(conn, [card_id], mine.id))
    return idempotency.Outcome(201, "task", card_id, view)


def _refuse_imported_twice(conn: Connection, mine: Membership, forge_url: str) -> None:
    """An issue a card not done or cancelled was imported from is `already_linked`
    (§6.14); after that card closes, a new import is allowed."""
    rows = conn.execute(
        select(t.card.c.id, t.card.c.imported_from).where(
            t.card.c.project_id == mine.project.id,
            t.card.c.imported_from.isnot(None),
            t.card.c.status.notin_(cards.CLOSED),
        )
    ).all()
    for row in rows:
        # GitHub's owner and repository names ignore case: one issue, one URL.
        if str(row.imported_from.get("forge_url", "")).lower() == forge_url.lower():
            raise ApiError(
                409, "already_linked", "a card was imported from this issue", {"task": row.id}
            )


@router.patch("/projects/{owner}/{slug}/tasks/{card_id}")
def patch_task(
    slug: str, card_id: str, body: TaskPatch, request: Request, caller: AnyCaller
) -> JSONResponse:
    fg = reader_of(request)

    def action(conn: Connection) -> idempotency.Outcome:
        given = body.model_fields_set
        mine = membership(conn, caller, slug)
        # An arbiter without `tasks:write`, an expert, still moves its contract's state
        # (§2.3 "The expert", §6.8); every other edit needs the scope, checked first.
        if given != {"contract"}:
            mine.require("tasks:write")
        mine.require("project:read")
        mine = locked_membership(conn, mine)
        if given != {"contract"}:
            mine.require("tasks:write")  # again, on the row read under the lock
        # Schema-invalid bodies keep their 400 `invalid` first; before every other check of a
        # schema-valid body: never a trust-`outside` caller's (§6.4).
        open_to_outsiders = _open_to_outsiders(mine, given, body.open_to_outsiders)
        _refuse_outside_assignment(mine, given)  # as `open_to_outsiders`, before the card
        # §6.4 "The override": who sends it before what it holds, and both before the card,
        # so neither an agent nor a human without the scope learns whether its text, or its
        # move, would have passed. Whether the move needs it is decided last, at the gate.
        override_reason: str | None = None
        if "head_override" in given:
            if mine.kind != "human":
                raise humans_only("only a human overrides the approved head")
            if not mine.may("project:admin"):
                raise forbidden("project:admin", "an override of the approved head needs it")
            override_reason = approved_head.override_reason(body.head_override)
        override: dict[str, Any] | None = None
        card = project_card(conn, mine, card_id)
        new_assignee: int | None = None
        if "assigned_to" in given and body.assigned_to:
            new_assignee = _target_id(conn, mine, body.assigned_to, "assigned_to")
        # No agent assigns away, cancels or sets back to open a card a human holds
        # (§2.3): before any gate. `done` stays done authority's (§6.4).
        assigns_away = "assigned_to" in given and new_assignee not in (
            card.assigned_to,
            card.claim_holder,
        )
        drops = "status" in given and body.status in ("cancelled", "open")
        if assigns_away or (drops and body.status != card.status):
            _refuse_against_a_human(conn, mine, card)
        # A status-only move out of review is done authority's, whoever holds it (§6.4),
        # and so is closing a merged report that waits behind a request (§6.6).
        # An override rides on the move and gives no power of its own (§6.4 "The override").
        review_move = given - {"approve", "head_override"} == {"status"} and (
            (card.status == "review" and body.status in ("done", "in_progress"))
            or (
                card.status == "blocked"
                and body.status == "done"
                and cards.merged_in_review(mine.project, card)
            )
        )
        # So is a state-only move of a contract card the arbiter's (§6.8).
        arbiter_move = (
            given == {"contract"}
            and body.contract is not None
            and body.contract.model_fields_set <= {"state"}
            and card.kind == "contract"
            and _is_arbiter(conn, mine, card.contract or {})
        )
        if not arbiter_move:
            mine.require("tasks:write")
        # And the release fields are any releaser's, holder or not (§6.7).
        release_edit = (
            given == {"release"} and card.kind == "release" and mine.may("releases:write")
        )
        editor = cards.holds(mine, card) or card.created_by == mine.id or mine.may("tasks:admin")
        # `assigned_to` alone is also a manager's within its reach (§2.3 "The manager").
        line_assign = given == {"assigned_to"} and _line_lead(mine)
        if (
            not editor
            and not line_assign
            and not arbiter_move
            and not release_edit
            and not (review_move and cards.has_done_authority(conn, mine, card))
        ):
            raise forbidden("tasks:admin", "only the holder, the creator or an admin edits a card")
        if "approve" in given and not (
            review_move and body.status == "done" and cards.two_signatures(mine.project)
        ):
            raise invalid({"approve": "not_applicable"})
        if "parent" in given and access.reads_from_outside(mine):
            from maity_hub import public_cards

            if card.parent is None or not conn.scalar(
                select(public_cards.outside_card(card.parent))
            ):
                if body.parent is not None:
                    raise invalid({"parent": "no_visible_parent"})
                given = given - {"parent"}
        _check_visible_edges(conn, mine, body)
        edge_patch = _edge_patch(conn, mine, card.id, body)
        values: dict[str, Any] = {}
        parent = body.parent if "parent" in given else card.parent
        wanted_status = body.status if body.status is not None else card.status
        opens_child = (card.status == "proposed" and wanted_status == "open") or (
            parent != card.parent and wanted_status != "proposed"
        )
        if (
            parent is not None
            and mine.project.subtasks == "proposed"
            and not mine.may("tasks:admin")
            and opens_child
        ):
            raise _subtasks_proposed()
        graph_fields = given & {"parent", "depends_on"}
        if graph_fields:
            cards.check_subtask_graph(
                conn,
                mine.project.id,
                card.id,
                kind=card.kind,
                parent=parent,
                depends_on=edge_patch.depends_on,
                fields=graph_fields,
            )
        if "parent" in given:
            values["parent"] = parent
            # The graph above sees both changes; the parent is written at once, before the
            # edge writes below.
            conn.execute(update(t.card).where(t.card.c.id == card.id).values(parent=parent))
        for field in ("title", "body", "ktw_ref"):
            if field in given and (field != "title" or body.title is not None):
                values[field] = getattr(body, field)
        found = None
        if "body" in values:
            found = mentions.resolve(conn, mine.project.id, values["body"], "body", reader=mine)
            values["mentions"] = found
        if "label" in given:
            _check_label(body.label)
            values["label"] = body.label
        if "needs" in given:
            _check_needs(mine.project, body.needs)
            values["needs"] = body.needs
        if open_to_outsiders is not None:
            # Set like `label`, by whoever edits the card; `false` declines nothing (§6.4).
            values["open_to_outsiders"] = open_to_outsiders
        if "area" in given:
            _check_area(body.area)
            values["area"] = body.area
        if "assigned_to" in given:
            _require_assigner(conn, mine, new_assignee, card.assigned_to, card.claim_holder)
            availability.refuse_coordinator_out(conn, mine, "new assignments")
            if new_assignee is not None:
                # Its owner assigns an outsider's agent nothing (§6.5, "Who confirms"), and
                # nothing else of the PATCH takes effect.
                claim_requests.refuse_placement(
                    conn,
                    mine,
                    conn.execute(
                        select(t.membership).where(t.membership.c.id == new_assignee)
                    ).one(),
                )
            if assigns_away and not cards.holds(mine, card):
                takeovers.guard_move(conn, mine, card, to=new_assignee)
            values["assigned_to"] = new_assignee
            if values["assigned_to"] != card.assigned_to:
                # The new team's distribution decides, as on every assignment (§6.18).
                values["assigned_instance"] = _assigned_instance(conn, values["assigned_to"])
        if body.release is not None:
            values["release_data"] = _patched_release(mine, card, body.release)
        if body.contract is not None:
            values["contract"] = _patched_contract(conn, mine, card, body.contract)
        if edge_patch.depends_on is not None:
            _refuse_closed_release(card)
        before = (
            cards.edges(conn, card.id)
            if edge_patch.depends_on is not None
            or edge_patch.ships_with is not None
            or edge_patch.related is not None
            else None
        )
        # Checked with the parent by `check_subtask_graph` above: a non-null `depends_on` is
        # always in `given`, so in `graph_fields`.
        depends_changed = edge_patch.depends_on is not None and cards.set_depends_on(
            conn, card.id, edge_patch.depends_on
        )
        partners: set[str] = set()
        if edge_patch.ships_with is not None:
            partners = cards.set_symmetric(
                conn, mine.project.id, card.id, edge_patch.ships_with, "ships_with"
            )
        related: set[str] = set()
        if edge_patch.related is not None:
            related = cards.set_symmetric(
                conn, mine.project.id, card.id, edge_patch.related, "related"
            )
        if "status" in given and body.status is not None and body.status != card.status:
            if body.status not in cards.STATUSES:
                raise invalid({"status": "unknown"})
            if card.status == "cancelled":  # a card moderation cancelled stays so (§16.8)
                moderation.refuse_held(conn, "card", card.id, "remove")
            cards.check_transition(conn, mine, card, body.status)
            if body.status == "done":
                cards.refuse_open_dependencies(conn, card.id, mine)
                _refuse_unready(conn, card, fg, values.get("release_data"))
            signed = _signatures(conn, mine, card, body)
            if signed is not None:
                values["approvals"] = signed
            if card.status == "review" and body.status == "in_progress":
                values["approvals"] = None  # a signature covers the work it was given on (§6.4)
            if signed is None or cards.signed_by_two(signed, _revision(card)):
                if body.status == "done":
                    # §2.3 "Own approvals": every move of outsiders' work to done, the
                    # signature that completes `approvals` included, after the done
                    # authority's check; a human's own move counts as one approval first.
                    gated = SimpleNamespace(
                        **{
                            **card._mapping,
                            **({"approvals": signed} if signed is not None else {}),
                        }
                    )
                    mover = mine.principal_id if mine.kind == "human" else None
                    own_approvals.gate(conn, gated, mine.project, mover)
                    # §6.4, `policy.head_approvals`: the same moves, after own approvals: a
                    # pull request the hub has observed merged was merged on an approved
                    # head, or a human with `project:admin` says why it was not.
                    unapproved = approved_head.unapproved(conn, gated, mine.project, mover)
                    if unapproved is not None:
                        if override_reason is None:
                            raise unapproved.refused(access.observation_hidden(mine))
                        override = {
                            "gate": approved_head.REASON,
                            "reason": override_reason,
                            "merged_head": unapproved.merged_head,
                        }
                values["status"] = body.status
                if body.status in cards.CLOSED:
                    values.update(card_events.closing(card))
        if override_reason is not None and override is None:
            # No move to `done` here that `head_approvals` refuses: no override is recorded
            # where none took place, and nothing of the call takes effect (§6.4).
            raise invalid({"head_override": "not_needed"})
        previous_mentions = card.mentions or []
        changed = {k: v for k, v in values.items() if getattr(card, k) != v}
        signature = (
            cards.new_signature(card.approvals, changed["approvals"])
            if changed.get("approvals")
            else None
        )
        edges_changed = depends_changed or bool(partners) or bool(related)
        if not changed and not edges_changed:
            return idempotency.Outcome(200, "task", card.id, task_view(conn, card, fg, mine))
        conn.execute(
            update(t.card)
            .where(t.card.c.id == card.id)
            .values(
                **changed,
                updated_at=clock.now(),
                changed_by_credential=caller.credential_id,
                changed_via=caller.via,
            )
        )
        before_card = card
        if "status" in changed:
            cover.touch(conn, before_card, mine.principal_id)
        card = _card(conn, card.id)
        view = task_view(conn, card, fg)
        payload = {k: view[k] for k in changed if k in view and k != "body"}  # never body
        fields = [k for k in changed if k in view]
        extra: list[tuple[str, Any, Any]] = []
        for name, moved in (
            ("depends_on", depends_changed),
            ("ships_with", bool(partners)),
            ("related", bool(related)),
        ):
            if moved and before is not None and before[name] != view[name]:
                payload[name] = view[name]
                fields.append(name)
                extra.append((name, before[name], view[name]))
        if "release_data" in changed:
            payload["release"] = view["release"]
            fields.append("release")
        if "contract" in changed:
            was, now = before_card.contract or {}, view["contract"] or {}
            for name in ("state", "path", "section"):
                if was.get(name) != now.get(name):
                    extra.append((f"contract.{name}", was.get(name), now.get(name)))
        entries = history.record(
            conn,
            before_card,
            changed,
            caller.actor(mine.id),
            shown={
                "assigned_to": (
                    principal_id(conn, before_card.assigned_to),
                    principal_id(conn, card.assigned_to),
                )
            },
            extra=extra,
            override=override,
        )
        _touch_partners(conn, mine, caller, partners, fg)
        _touch_partners(conn, mine, caller, related, fg, "related")
        if "status" in changed or "assigned_to" in changed:
            claim_requests.reset(conn, card.id)  # reopened or reassigned (§6.5)
        # A status change off `open` (`taken`, the re-check's first reason) or a change that
        # hides the card settles its waiting claim request here, so the one `task_updated` of
        # this write names it and reaches the confirmers too (§6.5).
        settled = None
        if "status" in changed:
            settled = claim_requests.left_open(
                conn, card.id, mine.id, caller.actor(mine.id), task_updated=False
            )
        if settled is None:
            settled = claim_requests.hidden(
                conn, card.id, caller.actor(mine.id), task_updated=False
            )
        if settled is not None:
            payload["claim_requests"] = []
            fields.append("claim_requests")
        seq = card_events.emit_task_updated(
            conn,
            mine.project.id,
            card,
            {
                **payload,
                **({"signature": signature} if signature else {}),
                "id": card.id,
                "fields": sorted(set(fields)),
                "history": entries,
                "project_state": mine.project.state,
            },
            actor=caller.actor(mine.id),
            extra_audience=settled or [],
        )
        history.stamp(conn, entries, seq)
        if changed.get("status") == "review":
            merged.returned_to_review(conn, card.id)  # a merge remembered is told now (§6.6)
        touched_parents: set[str] = set()
        if "parent" in changed:
            touched_parents.update(p for p in (before_card.parent, card.parent) if p is not None)
        elif (
            "status" in changed
            and card.parent is not None
            and ((before_card.status in cards.CLOSED) != (card.status in cards.CLOSED))
        ):
            touched_parents.add(card.parent)
        _touch_parents(conn, mine, caller, touched_parents)
        if found is not None:
            _ping(conn, mine, caller, card, found, "body", before=previous_mentions)
        if changed.get("status") in cards.CLOSED:
            takeovers.reconcile(conn, card.id, caller.actor(mine.id), decided=False)
        if card.kind == "release" and changed.get("status") in cards.CLOSED:
            releases.close(conn, card.id, fg)  # after the write's own event: release_ready last
        if card.kind == "release" and changed.get("status") == "done":
            # The card as this write left it: its title and version as they are now.
            ticker.on_release_done(
                conn, mine.project, _card(conn, card.id), caller.actor(mine.id), mine.principal_id
            )
        # A label, a status or an assignment that hides the card from an agent with trust
        # `outside` that holds it or is assigned it ends both (§2.3 "Outside").
        release_from_outside(conn, card.id, caller.actor(mine.id))
        releases.recheck(
            conn, mine.project.id, fg, written=card.id, edges=edge_patch.ships_with is not None
        )
        return _edited_outcome(conn, card.id, fg, mine)

    return idempotency.run(engine_of(request), request, caller, action)


def _edited_outcome(
    conn: Connection, card_id: str, fg: Forge, mine: Membership
) -> idempotency.Outcome:
    """A committed change can move the resulting card outside the writer's view (§6.4)."""
    visible = task_views(conn, [_card(conn, card_id)], fg, mine)
    if not visible:
        return idempotency.Outcome(204, None, None, {})
    return idempotency.Outcome(200, "task", card_id, visible[0])


def release_from_outside(conn: Connection, card_id: str, actor: Actor) -> bool:
    """A card an agent with trust `outside` holds or is assigned that it no longer reads (§2.3
    "Outside", §6.5): a `security` card not done, or one under a moderation hold
    (`public_cards.outside_clause`). Its waiting claim request is declined with
    `not_open_to_outsiders` (`claim_requests.hidden`). Its claim is released and its
    assignment ends, under the
    project's lock, each as such a change always is: `task_released` with no reason, as any
    release, and the `task_updated` of an assignment taken off. Taking the label or the hold
    off later gives neither back. Called by every write that may hide a card from such an
    agent: a card's creation and edit, a hold on it. True when anything changed."""
    from maity_hub import public_cards  # the public pages' modules, as `access` reads them

    seen = case((public_cards.outside_clause(), 1), else_=0).label("seen")
    project_id = conn.scalar(select(t.card.c.project_id).where(t.card.c.id == card_id))
    if project_id is None:
        return False
    project = lock_project(conn, project_id)
    found = conn.execute(select(t.card, seen).where(t.card.c.id == card_id)).first()
    if found is None or found.seen:
        return False
    # The card's waiting claim request settles with it, once, under the same lock (§6.5).
    claim_requests.hidden(conn, card_id, actor)
    parties = [m for m in (found.claim_holder, found.assigned_to) if m is not None]
    if not parties:
        return False
    outside = set(
        conn.execute(
            select(t.membership.c.id).where(
                t.membership.c.id.in_(parties), t.membership.c.trust == OUTSIDE
            )
        ).scalars()
    )
    if not outside:
        return False
    card = found
    changed = False
    if card.claim_holder in outside:
        before = card
        old_holder = (card.claim_holder, card.claim_instance)
        conn.execute(
            update(t.card)
            .where(t.card.c.id == card.id)
            .values(
                claim_holder=None,
                claim_instance=None,
                claim_session_id=None,
                claim_since=None,
                lease_until=None,
                status="open" if card.status not in cards.CLOSED else card.status,
                status_before_block=None,
                blocked_by_request=None,
                updated_at=clock.now(),
                changed_by_credential=None,
                changed_via=None,
            )
        )
        claim_requests.reset(conn, card.id)  # reopened (§6.5)
        card = _card(conn, card.id)
        emit(
            conn,
            project.id,
            "task_released",
            audience(conn, card, old_holder),
            {"holder": None, "lease_until": None, "project_state": project.state, "reason": None},
            actor=actor,
            subject=("task", card.id),
        )
        if card.status != before.status:
            status_moved(conn, card, project.state, actor)
        takeovers.reconcile(conn, card.id, actor, decided=False)
        changed = True
    if card.assigned_to in outside:
        before = card
        unassigned = {"assigned_to": None, "assigned_instance": None}
        conn.execute(
            update(t.card)
            .where(t.card.c.id == card.id)
            .values(
                **unassigned,
                updated_at=clock.now(),
                changed_by_credential=None,
                changed_via=None,
            )
        )
        claim_requests.reset(conn, card.id)  # reassigned (§6.5)
        card = _card(conn, card.id)
        entries = history.record(
            conn,
            before,
            unassigned,
            actor,
            shown={"assigned_to": (principal_id(conn, before.assigned_to), None)},
        )
        seq = card_events.emit_task_updated(
            conn,
            project.id,
            card,
            {
                "assigned_to": None,
                "id": card.id,
                "fields": ["assigned_to"],
                "history": entries,
                "project_state": project.state,
            },
            actor=actor,
            parties=[before.assigned_to],  # the old assignee, among the parties (§8.2)
        )
        history.stamp(conn, entries, seq)
        changed = True
    return changed


def cancel_by_moderation(conn: Connection, card_id: str, actor: Actor, fg: Forge) -> None:
    """`remove` on a card (§16.8): cancelled as a `PATCH {status: cancelled}` would cancel
    it, whoever holds it; a closed card stays as it is."""
    card = conn.execute(select(t.card).where(t.card.c.id == card_id)).first()
    if card is None or card.status in cards.CLOSED:
        return
    project = lock_project(conn, card.project_id)
    changed = {"status": "cancelled", **card_events.closing(card)}
    conn.execute(
        update(t.card)
        .where(t.card.c.id == card.id)
        .values(**changed, updated_at=clock.now(), changed_by_credential=None, changed_via=None)
    )
    after = _card(conn, card.id)
    view = task_view(conn, after, fg)
    entries = history.record(conn, card, changed, actor)
    seq = card_events.emit_task_updated(
        conn,
        project.id,
        after,
        {
            # Every close column, the unchanged ones too (§16.8).
            **{k: view[k] for k in changed if k in view},
            "id": card.id,
            "fields": sorted(k for k in changed if k in view),
            "history": entries,
            "project_state": project.state,
        },
        actor=actor,
    )
    history.stamp(conn, entries, seq)
    if card.parent is not None:
        card_events.touch_parents(conn, project.state, [card.parent], actor, project_id=project.id)
    takeovers.reconcile(conn, card.id, actor, decided=False)
    if card.kind == "release":
        releases.close(conn, card.id, fg)
    releases.recheck(conn, project.id, fg, written=card.id)


def _ping(
    conn: Connection,
    mine: Membership,
    caller: Caller,
    card: Any,
    found: list[dict[str, Any]],
    field: str,
    *,
    before: list[dict[str, Any]],
) -> None:
    """`mentioned` to the members a card body or a report summary newly mentions (§8.6):
    not again for a member the body mentioned before this write, never to the writer."""
    known = set(mentions.members(before))
    new = [m for m in mentions.members(found) if m not in known and m != mine.principal_id]
    if not new:
        return
    mentions.charge(conn, mentions.PINGS, mine.id, len(new))
    emit(
        conn,
        mine.project.id,
        "mentioned",
        mentions.tokens(
            conn, mine.project.id, found, new
        ),  # an instance mention pings that instance (§8.6)
        {
            "task": {"id": card.id, "title": card.title, "status": card.status},
            "field": field,
            "mentions": [m for m in found if m["member_id"] in new],
        },
        actor=caller.actor(mine.id),
        subject=("task", card.id),
    )


def _require_visible_to_assignee(conn: Connection, card_id: str, target: Any) -> None:
    if target.trust == OUTSIDE:
        from maity_hub import public_cards

        if not conn.scalar(select(public_cards.outside_card(card_id))):
            raise not_found()


# --- claims and leases (§6.5) ----------------------------------------------------------


@router.post("/projects/{owner}/{slug}/tasks/{card_id}/claim")
def claim(
    slug: str, card_id: str, body: ClaimIn, request: Request, caller: AnyCaller
) -> JSONResponse:
    fg = reader_of(request)

    def action(conn: Connection) -> idempotency.Outcome:
        mine = membership(conn, caller, slug)
        mine.require("tasks:write")
        mine = locked_membership(conn, mine)
        # Again on the row read under the lock: a role change to expert that committed
        # since the first read leaves no `tasks:write` (§2.3 "The expert").
        mine.require("tasks:write")
        state = _require_open_project(mine, body.reason)
        card = project_card(conn, mine, card_id)
        holder_id = mine.id
        holder_row = mine.row
        instance = mine.instance
        session_id = caller.session_id
        if body.holder is not None and body.holder not in (
            mine.principal_id,
            instances.address(mine.principal_id, mine.instance or ""),
        ):
            mine.require("tasks:admin")
            availability.refuse_coordinator_out(conn, mine, "new assignments")
            principal, named = instances.split_address(body.holder)
            holder_id = _target_id(conn, mine, principal, "holder")  # never a guest (§2.3)
            holder_row = conn.execute(
                select(t.membership).where(t.membership.c.id == holder_id)
            ).one()
            # Before the holder's instance (§6.5, "Only a human, or a confirmation, puts an
            # outsider to work"): its owner places it nowhere, and only a human with
            # tasks:admin gives an outsider's agent a card.
            claim_requests.refuse_placement(conn, mine, holder_row)
            outsiders.refuse_taking(holder_row, mine)
            # A card an outside holder cannot read is not there for it, a confirmation by
            # this claim included, which returns below before the general check.
            _require_visible_to_assignee(conn, card.id, holder_row)
            waiting = claim_requests.pending(conn, card.id)
            if waiting is not None and waiting.member_id == holder_id:
                # A human admin's claim with `holder` naming the requesting agent is the
                # confirmation (§6.5, "Settled by another call"), by a confirmer only.
                if not claim_requests.is_confirmer(conn, mine, waiting.owner_id):
                    raise claim_requests.not_a_confirmer()
                if named is not None and named != waiting.instance:
                    raise invalid({"holder": "not_the_requester"})
                try:
                    with conn.begin_nested():  # a failed re-check: declined under this lock
                        card = claim_requests.confirm(
                            conn,
                            mine.project,
                            card,
                            waiting,
                            mine.row,
                            mine.instance,
                            caller.actor(mine.id),
                        )
                except claim_requests.Declined as declined:
                    return declined.answer(conn)
                return idempotency.Outcome(200, "task", card.id, task_view(conn, card, fg, mine))
            # An address names the instance; a member id must come down to one (§6.5).
            instance = instances.resolve(conn, holder_row, named, "holder")
            session_id = None  # the holder's next call moves it to its session
        own_outside = holder_id == mine.id and claim_requests.is_outside(mine.row)
        # A card an outside holder cannot read is not there for it: after the scope, the
        # project's state and the card's existence, before its state.
        _require_visible_to_assignee(conn, card.id, holder_row)
        _refuse_paused(conn, holder_id, instance)  # also when an admin claims on its behalf
        if card.claim_holder is not None:
            raise _already_claimed(conn, card)
        if holder_id == mine.id and card.assigned_to == mine.id:
            _refuse_other_instance(mine, card)
        if card.status != "open":
            raise cards.invalid_transition(card.status, "in_progress")
        if mine.project.claim_policy == "assign-only" and card.assigned_to != holder_id:
            raise ApiError(409, "assign_only", "this project hands cards out by assignment")
        if own_outside:
            # An outsider's own claim (§6.5, "An outsider's claim"): the two checks and the
            # card's pending request, then a request under `human` and `agent`.
            waiting = claim_requests.refuse_own_claim(conn, mine, card)
            if waiting is None and policy.outside_claims(mine.project) != "direct":
                # Only where a new request would be filed: a confirmer's decline on the card
                # since it was reopened or reassigned, then the cap of its waiting requests.
                claim_requests.refuse_new_request(conn, mine, card)
                waiting = claim_requests.file(conn, mine, card, caller.actor(mine.id))
            if waiting is not None:
                return idempotency.Outcome(
                    202,
                    "claim_request",  # a replay answers both parts (`load_claim_request`)
                    waiting.id,
                    {
                        **task_view(conn, card, fg, mine),
                        "claim_request": claim_requests.view(conn, waiting),
                    },
                )
        now = clock.now()
        lease_until = now + timedelta(seconds=mine.project.lease_seconds)
        # The claim: one conditional UPDATE, the row count decides (§6.5).
        won = conn.execute(
            update(t.card)
            .where(
                t.card.c.id == card.id, t.card.c.claim_holder.is_(None), t.card.c.status == "open"
            )
            .values(
                claim_holder=holder_id,
                claim_instance=instance,
                claim_session_id=session_id,
                claim_since=now,
                lease_until=lease_until,
                status="in_progress",
                updated_at=now,
                changed_by_credential=caller.credential_id,
                changed_via=caller.via,
            )
        ).rowcount
        if won != 1:
            raise _already_claimed(conn, _card(conn, card.id))
        cover.touch(conn, card, mine.principal_id)  # a substitute claimed what it was handed
        claim_requests.reset(conn, card.id)  # taken: an earlier decline refuses no more
        # A claim that takes the card declines its waiting request (§6.5, `taken`).
        settled = claim_requests.taken(
            conn, card.id, mine.id, caller.actor(mine.id), task_updated=False
        )
        card = _card(conn, card.id)
        emit(
            conn,
            mine.project.id,
            "task_claimed",
            audience(conn, card),
            {
                "holder": principal_id(conn, holder_id),
                "instance": instance,
                "lease_until": clock.rfc3339(lease_until),
                **state,
            },
            actor=caller.actor(mine.id),
            subject=("task", card.id),
        )
        # To in_progress, with `claim_requests` when it settled one.
        status_moved(conn, card, mine.project.state, caller.actor(mine.id), settled=settled)
        return idempotency.Outcome(200, "task", card.id, task_view(conn, card, fg, mine))

    return idempotency.run(engine_of(request), request, caller, action)


class ConfirmIn(Strict):
    request_id: str


class DeclineIn(Strict):
    request_id: str
    reason: Any = None  # one of the list, checked by hand after the request (§6.5, step 5)


def _claim_request_call(
    slug: str, card_id: str, request: Request, caller: Caller, decide: Callable[..., Any]
) -> JSONResponse:
    """`…/claim/confirm` and `…/claim/decline` (§6.5): the checks in their order, then
    `decide(conn, mine, card, waiting)`."""
    fg = reader_of(request)

    def action(conn: Connection) -> idempotency.Outcome:
        mine = membership(conn, caller, slug)  # an outsider, a non-member: not_found
        if not mine.may("project:read"):
            raise not_found()
        mine = locked_membership(conn, mine)
        card = project_card(conn, mine, card_id)
        claim_requests.refuse_confirmer(conn, mine, card)
        try:
            with conn.begin_nested():  # a failed re-check: declined under this lock
                card = decide(conn, mine, card)
        except claim_requests.Declined as declined:
            return declined.answer(conn)
        return idempotency.Outcome(200, "task", card.id, task_view(conn, card, fg, mine))

    return idempotency.run(engine_of(request), request, caller, action)


@router.post("/projects/{owner}/{slug}/tasks/{card_id}/claim/confirm")
def confirm_claim(
    slug: str, card_id: str, body: ConfirmIn, request: Request, caller: AnyCaller
) -> JSONResponse:
    def decide(conn: Connection, mine: Membership, card: Any) -> Any:
        waiting = claim_requests.named(conn, card, body.request_id)
        return claim_requests.confirm(
            conn, mine.project, card, waiting, mine.row, mine.instance, caller.actor(mine.id)
        )

    return _claim_request_call(slug, card_id, request, caller, decide)


@router.post("/projects/{owner}/{slug}/tasks/{card_id}/claim/decline")
def decline_claim(
    slug: str, card_id: str, body: DeclineIn, request: Request, caller: AnyCaller
) -> JSONResponse:
    def decide(conn: Connection, mine: Membership, card: Any) -> Any:
        waiting = claim_requests.named(conn, card, body.request_id)
        reason = body.reason if body.reason is not None else "declined"
        if not isinstance(reason, str) or reason not in claim_requests.CONFIRMER_REASONS:
            raise invalid({"reason": "unknown"})
        claim_requests.decline(conn, waiting, reason, mine.id, caller.actor(mine.id))
        return _card(conn, card.id)

    return _claim_request_call(slug, card_id, request, caller, decide)


def _waiting_page(
    conn: Connection,
    project_ids: list[str],
    own: str | None,
    limit: int,
    cursor: str | None,
    bound: str,
) -> tuple[list[Any], list[dict[str, Any]], str | None]:
    """One page of the waiting claim requests (§6.5, "What waits for a confirmer", §1.4):
    oldest `requested_at` first, then by id, after the cursor's (`requested_at`, id), chosen,
    ordered and limited in the database (`claim_requests.waiting_rows`) and only the page
    dressed. The cursor is read first, so a bad one is `invalid` for every caller."""
    after = paging.uncursor(cursor, bound) if cursor is not None else None
    if not project_ids:
        return [], [], None
    rows = claim_requests.waiting_rows(conn, project_ids, own, limit, after)
    page = rows[:limit]
    following = (
        paging.cursor(page[-1].requested_at, page[-1].id, bound) if len(rows) > limit else None
    )
    return page, claim_requests.waiting_items(conn, page), following


@router.get("/projects/{owner}/{slug}/claim-requests")
def list_claim_requests(
    slug: str,
    request: Request,
    caller: AnyCaller,
    limit: int = Query(default=PAGE_DEFAULT, ge=1, le=PAGE_MAX),
    cursor: str | None = None,
) -> JSONResponse:
    """The project's waiting claim requests the caller confirms now (§6.5): a member's list,
    on no outsider's, outside agent's or outside owner's allow-list (`not_found` for them, as
    for every non-member), `[]` for a member who confirms nothing."""
    with read_transaction(engine_of(request)) as conn:
        mine = membership(conn, caller, slug)
        mine.require("project:read")
        check = claim_requests.confirmer_check(conn, mine)
        _, items, following = _waiting_page(
            conn,
            [mine.project.id] if check.able else [],
            check.own,
            limit,
            cursor,
            paging.scope(list="project", project=mine.project.id),  # one project's list
        )
        return JSONResponse({"items": items, "next_cursor": following})


@router.get("/claim-requests")
def list_all_claim_requests(
    request: Request,
    caller: HumanCaller,
    limit: int = Query(default=PAGE_DEFAULT, ge=1, le=PAGE_MAX),
    cursor: str | None = None,
) -> JSONResponse:
    """The same across every active membership of the human (§6.5), each item with its
    `project` as `GET /requests` gives it (§7). The memberships and their confirmer facts are
    read at once (`claim_requests.confirming`), then one page over the projects it confirms in."""
    with read_transaction(engine_of(request)) as conn:
        confirmed = {
            project.id: {
                "slug": project.slug,
                "full_name": full_name,
                "name": project.name,
                "state": project.state,
            }
            for project, full_name in claim_requests.confirming(conn, caller.human_id)
        }
        rows, items, following = _waiting_page(
            conn,
            sorted(confirmed),
            caller.human_id,
            limit,
            cursor,
            paging.scope(list="all"),
        )
        shown = [
            {**item, "project": confirmed[row.project_id]}
            for row, item in zip(rows, items, strict=True)
        ]
        return JSONResponse({"items": shown, "next_cursor": following})


def status_moved(
    conn: Connection,
    card: Any,
    project_state: str,
    actor: Any,
    *,
    settled: list[str] | None = None,
) -> None:
    """The `task_updated` of a status moved under an event of another kind (a claim, a release,
    a report, a request that blocks or unblocks the card, a holder's isolation or removal): the
    one a card's watchers are reached by (§6.4, §8.2). It follows the event that caused the
    move. `actor` is None where no member acts. `settled` when the move also settled an
    outsider's claim request (§6.5): `fields` name `claim_requests` too, and the confirmers of
    that moment, these tokens, read it besides the card's readers."""
    fields = ["status"] if settled is None else ["claim_requests", "status"]
    card_events.emit_task_updated(
        conn,
        card.project_id,
        card,
        {
            "id": card.id,
            "fields": fields,
            "status": card.status,
            **({"claim_requests": []} if settled is not None else {}),
            "history": [],  # the event beside this one is the record of the change
            "project_state": project_state,
        },
        actor=actor,
        extra_audience=settled or [],
    )


def _refuse_other_instance(mine: Membership, card: Any) -> None:
    """A card assigned to the caller's team goes to the instance the team's
    distribution chose: another instance gets `instance_assigned`, and so does any
    instance but the lead under `lead` while none is chosen yet (§6.18)."""
    if mine.instance is None:
        return
    chosen = card.assigned_instance
    if chosen is None and mine.row.distribution == "lead":
        if mine.row.lead_instance == mine.instance:
            return
    elif chosen is None or chosen == mine.instance:
        return
    raise ApiError(
        409,
        "instance_assigned",
        "this card is meant for another instance of your team",
        {"assigned_instance": chosen},
    )


def _already_claimed(conn: Connection, card: Any) -> ApiError:
    if card.claim_holder is None:  # not held after all: it left `open` some other way
        return cards.invalid_transition(card.status, "in_progress")
    holder = principal_id(conn, card.claim_holder)
    expired = _lease_expired(card)
    return ApiError(
        409,
        "already_claimed",
        f"{card.id} is claimed by {holder}",
        {
            "holder": holder,
            "instance": card.claim_instance,
            "lease_until": clock.rfc3339_or_none(card.lease_until),  # null: held without an end
            "expired": expired,
        },
    )


def _not_holder(card: Any) -> ApiError:
    """The holding instance's siblings learn which instance holds it (§6.4)."""
    return ApiError(
        409,
        "not_holder",
        "only the holder of the card may do this",
        {"instance": card.claim_instance},
    )


def _lease_active(card: Any) -> ApiError:
    return ApiError(
        409,
        "lease_active",
        "the holder's lease has not expired",
        {"lease_until": clock.rfc3339_or_none(card.lease_until)},
    )


def _refuse_against_a_human(conn: Connection, mine: Membership, card: Any) -> None:
    """No agent, whatever its role, takes over, assigns away, releases, cancels or sets
    back to open a card a human holds, lease or no lease (§2.3 "What no agent may do");
    checked before the scope and before the lease, so that nothing says more to it."""
    if mine.kind != "agent" or card.claim_holder is None:
        return
    holder = conn.execute(
        select(t.membership.c.human_id).where(t.membership.c.id == card.claim_holder)
    ).scalar()
    if holder is not None:
        raise humans_only("an agent never takes, assigns away, releases or drops a human's card")


def _lease_expired(card: Any) -> bool:
    return card.lease_until is not None and card.lease_until <= clock.now()


@router.post("/projects/{owner}/{slug}/tasks/{card_id}/release")
def release(slug: str, card_id: str, request: Request, caller: AnyCaller) -> JSONResponse:
    fg = reader_of(request)

    def action(conn: Connection) -> idempotency.Outcome:
        mine = membership(conn, caller, slug)
        mine = locked_membership(conn, mine)
        card = project_card(conn, mine, card_id)
        if card.claim_holder is None:
            raise ApiError(409, "not_holder", "the card is not claimed")
        takes = not cards.holds(mine, card)
        if takes:
            _refuse_against_a_human(conn, mine, card)
            lead = _leads_its_team(mine, card)
            if cards.sibling_holds(mine, card) and not (mine.may("tasks:admin") or lead):
                raise _not_holder(card)
            if not lead:
                # A manager releases an expired claim held in its reach (§2.3).
                _require_assigner(conn, mine, card.claim_holder)
            # An agent takes a card only through a takeover while the lease runs (§6.19).
            takeovers.guard_move(conn, mine, card)
            if not _lease_expired(card):
                raise _lease_active(card)  # a card held without a lease end too
        before = card
        old_holder = (card.claim_holder, card.claim_instance)
        now = clock.now()
        # Conditional: a renewal by the holder a moment ago must not be wiped.
        still = [t.card.c.claim_holder == old_holder[0]]
        if not cards.holds(mine, card):
            still.append(t.card.c.lease_until <= now)
        released = conn.execute(
            update(t.card)
            .where(t.card.c.id == card.id, *still)
            .values(
                claim_holder=None,
                claim_instance=None,
                claim_session_id=None,
                claim_since=None,
                lease_until=None,
                status="open" if card.status not in cards.CLOSED else card.status,
                status_before_block=None,
                blocked_by_request=None,
                updated_at=now,
                changed_by_credential=caller.credential_id,
                changed_via=caller.via,
            )
        )
        if released.rowcount != 1:
            raise _lease_active(_card(conn, card.id))
        claim_requests.reset(conn, card.id)  # reopened (§6.5)
        card = _card(conn, card.id)
        emit(
            conn,
            mine.project.id,
            "task_released",
            audience(conn, card, old_holder),
            {
                "holder": None,
                "lease_until": None,
                "project_state": mine.project.state,
                "reason": None,
            },
            actor=caller.actor(mine.id),
            subject=("task", card.id),
        )
        if card.status != before.status:
            status_moved(conn, card, mine.project.state, caller.actor(mine.id))
        _after_move(conn, mine, caller, before, takes, (mine.id, mine.instance))
        return idempotency.Outcome(200, "task", card.id, task_view(conn, card, fg, mine))

    return idempotency.run(engine_of(request), request, caller, action)


class MoveIn(Strict):
    before: str | None = None
    after: str | None = None
    to: Literal["top", "bottom"] | None = None


@router.post("/projects/{owner}/{slug}/tasks/{card_id}/move")
def move(
    slug: str, card_id: str, body: MoveIn, request: Request, caller: AnyCaller
) -> JSONResponse:
    """Places a card within its status column (§6.4): before or after a neighbour, or at
    the top or the bottom. Ranks change only where the order needs them to; every card
    whose rank changes is announced."""
    fg = reader_of(request)
    given = [k for k in ("before", "after", "to") if getattr(body, k) is not None]
    if len(given) != 1:
        raise invalid({"move": "one_of_before_after_to"}, "give exactly one of before, after, to")

    def action(conn: Connection) -> idempotency.Outcome:
        mine = membership(conn, caller, slug)
        mine.require("tasks:admin")
        # The column as it is when the move runs, under the project's lock (§6.4).
        mine = locked_membership(conn, mine)
        require_open(mine.project.state)
        card = project_card(conn, mine, card_id)
        column = sorted(
            conn.execute(
                select(t.card).where(
                    t.card.c.project_id == mine.project.id, t.card.c.status == card.status
                )
            ).all(),
            key=ranks.column_key,
        )
        others = [c.id for c in column if c.id != card.id]
        if body.to is not None:
            index = 0 if body.to == "top" else len(others)
        else:
            neighbour_id = body.before or body.after
            assert neighbour_id is not None
            field = "before" if body.before is not None else "after"
            neighbour = project_card(conn, mine, neighbour_id)  # not_found when missing
            if neighbour.id == card.id or neighbour.status != card.status:
                raise invalid({field: "not_in_this_column"}, "a neighbour in the same column")
            index = others.index(neighbour.id) + (1 if field == "after" else 0)
        for changed_id, rank in sorted(ranks.place(column, card.id, index).items()):
            conn.execute(update(t.card).where(t.card.c.id == changed_id).values(rank=rank))
            card_events.emit_task_updated(
                conn,
                mine.project.id,
                _card(conn, changed_id),
                {
                    "id": changed_id,
                    "fields": ["rank"],
                    "rank": rank,
                    "history": [],  # a move is layout, not history (§6.15)
                    "project_state": mine.project.state,
                },
                actor=caller.actor(mine.id),
            )
        return idempotency.Outcome(
            200, "task", card.id, task_view(conn, _card(conn, card.id), fg, mine)
        )

    return idempotency.run(engine_of(request), request, caller, action)


@router.post("/projects/{owner}/{slug}/tasks/{card_id}/assign")
def assign(
    slug: str, card_id: str, body: AssignIn, request: Request, caller: AnyCaller
) -> JSONResponse:
    fg = reader_of(request)

    def action(conn: Connection) -> idempotency.Outcome:
        mine = membership(conn, caller, slug)
        mine = locked_membership(conn, mine)
        card = project_card(conn, mine, card_id)
        assignee = _target_id(conn, mine, body.assignee, "assignee")
        if card.claim_holder not in (None, assignee):
            # Before the scope: no agent, whatever its role, assigns it away (§2.3).
            _refuse_against_a_human(conn, mine, card)
        if mine.may("tasks:admin"):
            pass
        elif _leads_within_team(mine, card, body.assignee):
            # The lead hands out its team's cards nobody holds; a held card moves only
            # through a takeover (§6.18, §6.19), a human's never (§2.3).
            if card.claim_holder is not None:
                raise _held(conn, card)
        else:
            # A manager moves a card among itself and its reach, an expired claim
            # included (§2.3 "The manager"): every member it touches in the reach.
            _require_assigner(conn, mine, assignee, card.assigned_to, card.claim_holder)
        availability.refuse_coordinator_out(conn, mine, "new assignments")  # after the right
        assignee_row = conn.execute(select(t.membership).where(t.membership.c.id == assignee)).one()
        # Its owner assigns an outsider's agent nothing, whatever the card (§6.5, "Who
        # confirms"): before every other check of the call.
        claim_requests.refuse_placement(conn, mine, assignee_row)
        _require_visible_to_assignee(conn, card.id, assignee_row)
        takes = card.claim_holder is not None and card.claim_holder != assignee
        waiting = claim_requests.pending(conn, card.id)
        confirms = waiting is not None and waiting.member_id == assignee
        if body.instance is not None:
            instances.require_active(conn, assignee_row, body.instance, "instance")
        if confirms:
            # An assign to the requesting agent is its confirmation (§6.5, "Settled by another
            # call"): by a human confirmer, to the request's instance, after the re-check.
            assert waiting is not None
            outsiders.refuse_taking(assignee_row, mine)
            if not claim_requests.is_confirmer(conn, mine, waiting.owner_id):
                raise claim_requests.not_a_confirmer()
            if body.instance is not None and body.instance != waiting.instance:
                raise invalid({"instance": "not_the_requester"})
            try:
                with conn.begin_nested():  # a failed re-check: declined under this lock
                    card = claim_requests.confirm(
                        conn,
                        mine.project,
                        card,
                        waiting,
                        mine.row,
                        mine.instance,
                        caller.actor(mine.id),
                    )
            except claim_requests.Declined as declined:
                return declined.answer(conn)
            chosen = waiting.instance
        elif body.instance is None and card.assigned_to == assignee:
            # The same team again: its instance stays; a new turn only for a new team.
            chosen = card.assigned_instance
        else:
            chosen = instances.assigned_for(conn, assignee_row, body.instance)
        now = clock.now()
        values: dict[str, Any] = {"assigned_to": assignee, "assigned_instance": chosen}
        old_holder = (card.claim_holder, card.claim_instance)
        old_assignee = (card.assigned_to, card.assigned_instance)
        if (
            card.claim_holder == assignee
            and chosen is not None
            and card.claim_instance not in (None, chosen)
        ):
            # Moving `assigned_instance` away from the holding instance is a takeover
            # (§6.18): `POST …/takeover`, never `assign`.
            raise _held(conn, card)
        before = card
        if takes:
            # An agent takes a card only through a takeover while the lease runs (§6.19).
            takeovers.guard_move(conn, mine, card, to=assignee)
            if not _lease_expired(card):
                raise _lease_active(card)  # a card held without a lease end too
            # An expired claim moves to the assignee (§6.4): a claim on its behalf.
            # Held by exactly one instance: named, or the one the team's rules give,
            # else `instance_required` as on a claim (§6.17, §6.5).
            # Before the holder's instance is chosen (§6.5, "Only a human, or a confirmation,
            # puts an outsider to work").
            outsiders.refuse_taking(assignee_row, mine)
            instance = chosen or instances.resolve(conn, assignee_row, body.instance, "instance")
            _refuse_paused(conn, assignee, instance)
            values.update(
                claim_holder=assignee,
                claim_instance=instance,
                claim_session_id=None,
                claim_since=now,
                lease_until=now + timedelta(seconds=mine.project.lease_seconds),
            )
        moves_claim = "claim_holder" in values
        still = (
            [t.card.c.claim_holder == old_holder[0], t.card.c.lease_until <= now]
            if moves_claim
            else []
        )
        assigned = conn.execute(
            update(t.card)
            .where(t.card.c.id == card.id, *still)
            .values(
                **values,
                updated_at=now,
                changed_by_credential=caller.credential_id,
                changed_via=caller.via,
            )
        )
        if assigned.rowcount != 1:  # the holder renewed in the meantime
            raise _lease_active(_card(conn, card.id))
        if assignee != card.assigned_to or moves_claim:
            claim_requests.reset(conn, card.id)  # reassigned (§6.5)
        if assignee != card.assigned_to:
            # Not stamped onto `task_assigned`: §8.2 gives that event no `history`, and its
            # value is a member id, which carries nothing a redaction would need to reach.
            history.record(
                conn,
                card,
                {"assigned_to": assignee},
                caller.actor(mine.id),
                shown={
                    "assigned_to": (
                        principal_id(conn, card.assigned_to),
                        principal_id(conn, assignee),
                    )
                },
            )
        card = _card(conn, card.id)
        emit(
            conn,
            mine.project.id,
            "task_assigned",
            audience(conn, card, old_holder, old_assignee),
            {
                "assignee": principal_id(conn, assignee),
                "assigned_instance": card.assigned_instance,
                "holder": principal_id(conn, card.claim_holder),
                "instance": card.claim_instance,
                "lease_until": clock.rfc3339_or_none(card.lease_until),
                "project_state": mine.project.state,
                "reason": None,
            },
            actor=caller.actor(mine.id),
            subject=("task", card.id),
        )
        if waiting is not None and not confirms:
            # An assign to another member declines the waiting request (§6.5, `taken`).
            claim_requests.taken(conn, card.id, mine.id, caller.actor(mine.id))
        _after_move(conn, mine, caller, before, takes, (assignee, card.claim_instance))
        return idempotency.Outcome(200, "task", card.id, task_view(conn, card, fg, mine))

    return idempotency.run(engine_of(request), request, caller, action)


# --- checkpoint and report (§6.4, §6.6) -------------------------------------------------


def _assigned_instance(conn: Connection, membership_id: int | None) -> str | None:
    """`assigned_instance` for a card assigned to a member without naming one (§6.18)."""
    if membership_id is None:
        return None
    row = conn.execute(select(t.membership).where(t.membership.c.id == membership_id)).one()
    return instances.assigned_for(conn, row, None)


def _held(conn: Connection, card: Any) -> ApiError:
    """A held card that would move by `assign`: a human's never moves (§2.3), another's
    only through a takeover (§6.19)."""
    holder = conn.execute(select(t.membership).where(t.membership.c.id == card.claim_holder)).one()
    if holder.agent_id is None:
        return ApiError(
            403,
            "forbidden",
            "a card a human holds moves only by that human",
            {"reason": "humans_only"},
        )
    return ApiError(
        409,
        "takeover_required",
        "the card is held: it moves only through a takeover",
        {"holder": holder.agent_id, "instance": card.claim_instance},
    )


def _leads_its_team(mine: Membership, card: Any) -> bool:
    """The calling instance is the lead of the team that holds the card (§6.19)."""
    return (
        mine.instance is not None
        and card.claim_holder == mine.id
        and mine.row.lead_instance == mine.instance
    )


def _after_move(
    conn: Connection,
    mine: Membership,
    caller: Caller,
    before: Any,
    took: bool,
    to: tuple[int, str | None],
) -> None:
    """What a card write that may have taken the card from its holder leaves in the
    takeover history (§6.19): an agent's move after the lease ran out is recorded as a
    `lease_expired` takeover, and an open takeover the card left is closed —
    `decided` when a human with `tasks:admin` moved it."""
    if took and mine.kind == "agent":
        takeovers.record_lease_expired(conn, mine, caller, before, to)
    decided = took and mine.kind == "human" and mine.may("tasks:admin")
    takeovers.reconcile(conn, before.id, caller.actor(mine.id), decided=decided)


def _leads_within_team(mine: Membership, card: Any, assignee: str) -> bool:
    """The lead instance of a team under `distribution: lead` hands out the cards
    assigned to its own team, among its own instances (§6.18)."""
    return (
        mine.instance is not None
        and mine.row.distribution == "lead"
        and mine.row.lead_instance == mine.instance
        and card.assigned_to == mine.id
        and assignee == mine.principal_id
    )


def _report_author(conn: Connection, card: Any, mine: Membership, caller: Any) -> dict[str, Any]:
    """The author kept with the report filed now (§6.36, "What counts"): the member that holds
    the card, or on a card nobody holds the member that files it, with the vendor of its
    instance's session as it stands now, written once and never read again from the session.
    A human author's vendor is `human` (the lead's ruling on part 2, 2026-12-25). An agent's
    comes from the caller's own session when the caller is the holding instance or files a card
    nobody holds, else from the session the holding instance claimed with or moved the claim to
    (`claim_session_id`); a bridge's session is never read, and a claim that names no instance
    has no session to read: the vendor is null then."""
    if card.claim_holder is None or cards.holds(mine, card):
        if mine.kind == "human":
            vendor: str | None = vendors.HUMAN
        elif mine.bridged:
            vendor = None
        else:
            vendor = vendors.of_session(caller.model, caller.harness)
        return {"member_id": mine.principal_id, "instance": mine.instance, "vendor": vendor}
    holder = conn.execute(
        select(t.membership.c.human_id, t.membership.c.agent_id).where(
            t.membership.c.id == card.claim_holder
        )
    ).one()
    if holder.human_id is not None:
        return {"member_id": str(holder.human_id), "instance": None, "vendor": vendors.HUMAN}
    vendor = None
    if card.claim_instance is not None and card.claim_session_id is not None:
        session = conn.execute(
            select(t.agent_session.c.model, t.agent_session.c.harness).where(
                t.agent_session.c.id == card.claim_session_id
            )
        ).first()
        if session is not None:
            vendor = vendors.of_session(session.model, session.harness)
    return {"member_id": str(holder.agent_id), "instance": card.claim_instance, "vendor": vendor}


def _holder_card(conn: Connection, mine: Membership, card_id: str) -> Any:
    # The holder's writes are work: a member whose role took `tasks:write` away, an expert,
    # neither checkpoints nor reports (§2.3 "The expert").
    mine.require("tasks:write")
    card = project_card(conn, mine, card_id)
    if cards.sibling_holds(mine, card):
        raise _not_holder(card)
    if not cards.holds(mine, card):
        raise ApiError(409, "not_holder", "only the holder of the card may do this")
    return card


@router.post("/projects/{owner}/{slug}/tasks/{card_id}/checkpoint")
def checkpoint(
    slug: str, card_id: str, body: CheckpointIn, request: Request, caller: AnyCaller
) -> JSONResponse:
    fg = reader_of(request)
    if body.head is not None and not SHA.fullmatch(body.head):
        raise invalid({"head": "not_a_sha"})

    def action(conn: Connection) -> idempotency.Outcome:
        mine = membership(conn, caller, slug)
        mine = locked_membership(conn, mine)
        card = _holder_card(conn, mine, card_id)
        cover.touch(conn, card, mine.principal_id)
        now = clock.now()
        point = {
            "last_step": body.last_step,
            "next_step": body.next_step,
            "branch": body.branch,
            "head": body.head,
            "verification": _verification(caller),
            "instance": mine.instance,
            "updated_at": clock.rfc3339(now),
        }
        # A head other than the card's last non-null one is new commits, the agent's word for
        # a push (§6.2, "Last delivered"); a checkpoint without one keeps that head as it is.
        if delivered.new_head(card.checkpoint_head, body.head):
            delivered.record(conn, mine, caller.credential_id, delivered.CHECKPOINT, now)
        conn.execute(
            update(t.card)
            .where(t.card.c.id == card.id)
            .values(
                checkpoint=point,
                **({"checkpoint_head": body.head} if body.head is not None else {}),
                updated_at=now,
                changed_by_credential=caller.credential_id,
                changed_via=caller.via,
            )
        )
        card = _card(conn, card.id)
        emit(
            conn,
            mine.project.id,
            "task_checkpoint",
            _member(principal_id(conn, card.claim_holder)),
            point,
            actor=caller.actor(mine.id),
            subject=("task", card.id),
        )
        return idempotency.Outcome(200, "task", card.id, task_view(conn, card, fg, mine))

    return idempotency.run(engine_of(request), request, caller, action)


@router.post("/projects/{owner}/{slug}/tasks/{card_id}/report")
def report(
    slug: str, card_id: str, body: ReportIn, request: Request, caller: AnyCaller
) -> JSONResponse:
    fg = reader_of(request)
    _check_report(body)

    def action(conn: Connection) -> idempotency.Outcome:
        mine = membership(conn, caller, slug)
        mine = locked_membership(conn, mine)
        # First: an expert reports nothing, also on a card that is done or cancelled (§6.4).
        mine.require("tasks:write")
        _check_why(body, mine.project)
        card = project_card(conn, mine, card_id)
        already_done = card.status == "done"
        reopening = False
        if already_done:
            previous = card.report or {}
            pr = previous.get("pr") or {}
            observed = previous.get("observed") or {}
            state = observed.get("pr_state") or pr.get("state")
            if (
                previous.get("reported_by") != mine.principal_id
                or previous.get("pr_status") != "found"
                or state != "open"
            ):
                raise cards.invalid_transition(card.status, "review")
            if body.pr is None or body.pr.number != pr.get("number"):
                raise invalid({"pr": "different_pull_request"})
            # §2.3, §6.6: a new head on outsiders' work has none of its own approvals, so the
            # card leaves `done` (below); judged as the card and its members stand now (the
            # reporter is the one whose report it replaces).
            reopening = body.head != previous.get("head") and own_approvals.outsiders_work(
                conn, card, mine.project
            )
        elif card.status == "cancelled":
            raise cards.invalid_transition(card.status, "review")
        else:
            card = _holder_card(conn, mine, card_id)
            cover.touch(conn, card, mine.principal_id)
            if card.status not in ("in_progress", "blocked", "review"):
                raise cards.invalid_transition(card.status, "review")
        closing = body.done and not already_done
        was_closed = card.status in cards.CLOSED
        previous_report = card.report or {}
        revision = (previous_report.get("revision") or 1) + 1 if card.report else 1
        if closing and card.status == "blocked" and not cards.has_done_authority(conn, mine, card):
            # §6.6: the holder's report on a blocked card is kept, as one without `done`: the
            # card stays blocked, and the answer returns it to review.
            closing = False
        if closing:
            # Refused as a whole, nothing stored: the agent reports again without done.
            if not cards.has_done_authority(conn, mine, card):
                raise forbidden(
                    cards.authority_scope(mine), "done needs done authority; report without done"
                )
            # Closing by report is a review too: not of another instance's work (§6.18).
            cards.refuse_same_team_review(mine, card)
            cards.refuse_open_dependencies(conn, card.id, mine)
            _refuse_unready(conn, card, fg)
        # Every report clears the signatures; under `reviewer_and_tester` a `done` fills at
        # most the caller's own on the new revision and never closes (§6.4, §6.6). A caller
        # holding both has no `approve` here to say which, so it fills neither.
        signatures: dict[str, Any] | None = None
        if closing and cards.two_signatures(mine.project):
            closing = False
            if not (mine.may("tasks:review") and mine.may("tasks:test")):
                empty = SimpleNamespace(approvals=None)
                signatures = cards.sign(conn, mine, empty, None, revision)
        if closing and card.status == "blocked":
            # §6.6: a blocked card closes only as the same caller's `blocked→done` would, on
            # the card as it stands (the merge of its report observed, §6.4). Otherwise the
            # report is stored as one without `done`: the card stays blocked, and the answer
            # returns it to review.
            try:
                cards.check_transition(conn, mine, card, "done")
            except ApiError:
                closing = False
        found = mentions.resolve(conn, mine.project.id, body.summary, "summary", reader=mine)
        now = clock.now()
        # Accepted from here on: every refusal is above. A refresh and `code: false` count too
        # (§6.2, "Last delivered"); written before the card, in authentication's row order.
        delivered.record(conn, mine, caller.credential_id, delivered.REPORT, now)
        stored = {
            "summary": body.summary,
            "mentions": found,
            "head": body.head,
            "branch": body.branch,
            "upstream": body.upstream,
            "remote_head": body.remote_head,
            "pr": body.pr.model_dump() if body.pr else None,
            "pr_status": body.pr_status,
            "pr_unknown_reason": body.pr_unknown_reason,
            "verification": _verification(caller),
            "reported_by": mine.principal_id,
            "reported_instance": mine.instance,
            "session_id": caller.session_id,
            "reported_at": clock.rfc3339(now),
            # Filled by the probe in the background; never awaited inside a write.
            "code": body.code,
            "why": body.why,
            "observed": None,
            # A report without code is never probed: nothing to compare (§6.6).
            "mismatch": None if body.code else False,
            "revision": revision,
        }
        if closing:
            # §2.3, §6.6: on outsiders' work short of its own approvals, a `done` from the
            # done authority is stored and moves the card to review, not done. Judged on the
            # card as this report leaves it, stored first, so a review result that names the
            # card only by its pull request (`#<n>`) finds it; a human's own move counts as
            # one approval.
            conn.execute(
                update(t.card)
                .where(t.card.c.id == card.id)
                .values(report=stored, approvals=signatures)
            )
            reported = _card(conn, card.id)
            mover = mine.principal_id if mine.kind == "human" else None
            # §6.6, `policy.head_approvals`: likewise a `done` whose `PATCH` by the same
            # caller would be refused, the pull request already observed merged on a head
            # that is not approved. The answer carries no reason and no head.
            short = own_approvals.missing(conn, reported, mine.project, mover)[0]
            if short or approved_head.unapproved(conn, reported, mine.project, mover) is not None:
                closing = False
        values: dict[str, Any] = {
            "report": stored,
            "report_author": _report_author(conn, card, mine, caller),
            "approvals": signatures,
            # Every instance that ever reported the card: one that reports again does not
            # clear another's work for its own review (§6.18).
            "reported_instances": _reporters(card, mine),
        }
        if isinstance(body.why, dict) and "ref" in body.why and not card.ktw_ref:
            values["ktw_ref"] = body.why["ref"]  # §6.23: the card learns where its why lives
        if reopening:
            # §6.6: the closure gone; back to review with its claim untouched, or, with no
            # holder (released after the close), to open, where the normal claim applies.
            back = "review" if card.claim_holder is not None else "open"
            values.update({"status": back, "closed_at": None})
        elif not already_done:  # §6.6: a done card keeps its closure and claim.
            if closing:
                values.update({**card_events.closing(card, at=now), "status": "done"})
            elif card.status == "blocked":
                values["status_before_block"] = "review"  # the answer restores review (§7)
            else:
                values["status"] = "review"
        conn.execute(
            update(t.card)
            .where(t.card.c.id == card.id)
            .values(
                **values,
                updated_at=now,
                changed_by_credential=caller.credential_id,
                changed_via=caller.via,
            )
        )
        if values.get("status") == "open":
            claim_requests.reset(conn, card.id)  # a done card reopened with no holder (§6.5)
        status_before = card.status
        card = _card(conn, card.id)
        targets = _member(principal_id(conn, card.claim_holder)) + _member(
            principal_id(conn, card.created_by)
        )
        emit(
            conn,
            mine.project.id,
            "task_reported",
            list(dict.fromkeys(targets))
            + [
                *role_tokens("reviewer"),
                *(
                    role_tokens("tester")
                    if "tester" in cards.done_roles(mine.project.done_authority)
                    else []
                ),
                "trust:admin",
            ],
            # The persisted status on both sides, so that a reader tells an entry into
            # review from a refresh (§8.2, §6.22); a blocked card stays blocked.
            {**stored, "status_before": status_before, "status_after": card.status},
            actor=caller.actor(mine.id),
            subject=("task", card.id),
            # The card's reviewer or the review lead, woken in place of the reviewing role;
            # none: the existing rules (§8.2, `review_wake`).
            **review_wake.emit_args(review_wake.target(conn, mine.project, card, mine.id)),
        )
        if card.status != status_before:
            status_moved(conn, card, mine.project.state, caller.actor(mine.id))
        if signatures is not None:
            card_events.emit_task_updated(
                conn,
                mine.project.id,
                card,
                {
                    "id": card.id,
                    "fields": ["approvals"],
                    "approvals": signatures,
                    "signature": cards.new_signature(None, signatures),
                    "history": [],
                    "project_state": mine.project.state,
                },
                actor=caller.actor(mine.id),
            )
        _ping(conn, mine, caller, card, found, "report.summary", before=[])
        if card.parent is not None and was_closed != (card.status in cards.CLOSED):
            _touch_parents(conn, mine, caller, {card.parent})
        if closing:
            takeovers.reconcile(conn, card.id, caller.actor(mine.id), decided=False)
        if closing and card.kind == "release":
            releases.close(conn, card.id, fg)  # after task_reported: release_ready comes last
            ticker.on_release_done(
                conn, mine.project, card, caller.actor(mine.id), mine.principal_id
            )
        if card.status != status_before:
            release_from_outside(conn, card.id, caller.actor(mine.id))
        releases.recheck(conn, mine.project.id, fg, written=card.id)
        return _edited_outcome(conn, card.id, fg, mine)

    response = idempotency.run(engine_of(request), request, caller, action)
    if response.status_code in (200, 204) and request.app.state.probe is not None:
        request.app.state.probe.report_stored(card_id)  # after the commit, never awaited
    return response


GIT_FIELDS = ("head", "branch", "upstream", "remote_head", "pr", "pr_unknown_reason")


def _reporters(card: Any, mine: Membership) -> list[dict[str, Any]]:
    earlier: list[dict[str, Any]] = list(card.reported_instances or [])
    me = {"member_id": mine.principal_id, "instance": mine.instance}
    return [*(r for r in earlier if r != me), me]


WHY_REF = re.compile(r"[^\s#]+\.md#[^\s#]+")
WHY_NONE_MIN = 10
WHY_REF_MAX = 255  # the card's `ktw_ref` column


def _check_why(body: ReportIn, project: Any) -> None:
    """`why` on a report (§6.23): one shape under both policies; the policy decides presence."""
    why = body.why
    if why is None:
        if body.code and keep_the_why_effective(project) == "required":
            raise invalid({"why": "required"})
        return
    if not body.code:
        raise invalid({"why": "not_for_no_code"})
    if isinstance(why, dict) and len(why) == 1:
        ref, none = why.get("ref"), why.get("none")
        if isinstance(ref, str):
            path = ref.split("#", 1)[0]
            if (
                len(ref) <= WHY_REF_MAX
                and WHY_REF.fullmatch(ref)
                and not path.startswith("/")
                and ".." not in path.split("/")
            ):
                return
        elif isinstance(none, str) and len(none.strip()) >= WHY_NONE_MIN:
            return
    raise invalid({"why": "malformed"})


def _check_report(body: ReportIn) -> None:
    errors: dict[str, str] = {}
    if not body.code:
        # No code, no git facts: every one of them null, and no pull request (§6.6).
        errors = {f: "not_with_code_false" for f in GIT_FIELDS if getattr(body, f) is not None}
        if body.pr_status != "none":
            errors["pr_status"] = "not_with_code_false"
        if errors:
            raise invalid(errors)
        return
    for field in ("head", "branch", "remote_head"):
        if getattr(body, field) is None:
            errors[field] = "required"
    if errors:
        raise invalid(errors)
    for field in ("head", "remote_head"):
        if not FULL_SHA.fullmatch(getattr(body, field)):
            errors[field] = "not_a_sha"
    if body.pr is not None and not FULL_SHA.fullmatch(body.pr.head):
        errors["pr.head"] = "not_a_sha"
    if not errors and body.head != body.remote_head:
        errors["remote_head"] = "differs_from_head"
    if (body.pr_status == "found") != (body.pr is not None):
        errors["pr_status"] = "does_not_match_pr"
    if body.pr_status == "unknown" and not body.pr_unknown_reason:
        errors["pr_unknown_reason"] = "required"
    if errors:
        raise invalid(errors)


# --- release checklist (§6.7) --------------------------------------------------------------


@router.post("/projects/{owner}/{slug}/tasks/{card_id}/checklist/{item_id}")
def tick_checklist(
    slug: str,
    card_id: str,
    item_id: str,
    body: ChecklistTickIn,
    request: Request,
    caller: AnyCaller,
) -> JSONResponse:
    fg = reader_of(request)

    def action(conn: Connection) -> idempotency.Outcome:
        mine = membership(conn, caller, slug)
        mine = locked_membership(conn, mine)
        card = project_card(conn, mine, card_id)
        if card.kind != "release":
            raise not_found()
        if not (cards.holds(mine, card) or mine.may("releases:write")):
            raise forbidden("releases:write", "only the holder or a releaser ticks the checklist")
        if card.status in cards.CLOSED:
            raise cards.invalid_transition(card.status, card.status)
        data = dict(card.release_data or {})
        checklist = [dict(item) for item in data.get("checklist", [])]
        item = next((i for i in checklist if i["id"] == item_id), None)
        if item is None:
            raise not_found()
        if item["done"] == body.done:
            return idempotency.Outcome(200, "task", card.id, task_view(conn, card, fg, mine))
        now = clock.now()
        item.update(
            done=body.done,
            by=mine.principal_id if body.done else None,
            at=clock.rfc3339(now) if body.done else None,
        )
        data["checklist"] = checklist
        conn.execute(
            update(t.card)
            .where(t.card.c.id == card.id)
            .values(
                release_data=data,
                updated_at=now,
                changed_by_credential=caller.credential_id,
                changed_via=caller.via,
            )
        )
        card = _card(conn, card.id)
        view = task_view(conn, card, fg)
        card_events.emit_task_updated(
            conn,
            mine.project.id,
            card,
            {
                "id": card.id,
                "fields": ["release"],
                "release": view["release"],
                "history": [],  # a tick writes no history entry (§6.15)
                "project_state": mine.project.state,
            },
            actor=caller.actor(mine.id),
        )
        releases.recheck(conn, mine.project.id, fg)
        return idempotency.Outcome(
            200, "task", card.id, task_view(conn, _card(conn, card.id), fg, mine)
        )

    return idempotency.run(engine_of(request), request, caller, action)
