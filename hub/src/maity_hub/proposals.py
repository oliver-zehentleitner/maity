"""Changes that wait for a human's go (docs/api.md §2.3 ᵃ, §19.2, and the slices that
reuse it).

A proposal is a request that carries what to do once it is answered:
`request.proposal = {"kind": <kind>, ...}`, whatever its class and addressee. Many kinds
are a `consent` to `owner`; others are, for example, a `decision` to `trust:admin` with
replies of their own (§6.19's escalated takeover), and a kind may let an agent answer
(`Answerer.humans_only=False`). Each kind registers how it is settled, who may answer
it, and optionally what its request shows. `routes/requests.py`
calls `settle` wherever a request closes — an answer, a withdrawal, and every close the
hub makes itself (`close_request`) — and `inbox` asks `answerer` before offering or
accepting an answer, so a new kind needs neither its own column nor its own branch in
the routes. A kind the hub does not know fails loud on that request only: its answer
and withdrawal are refused, and no list or resume packet offers it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, select

from maity_hub import tables as t
from maity_hub.config import Settings
from maity_hub.errors import ApiError
from maity_hub.events import Actor


@dataclass(frozen=True)
class Settlement:
    """What a kind's `settle` is told: the request, its proposal and how it closed."""

    request: Any  # the request row
    proposal: dict[str, Any]
    outcome: str  # go, no (any other answer), withdrawn
    proposer: Actor  # the membership and session that asked: the change's actor
    approver: str | None  # the answering principal on go and no; None when withdrawn
    closer: Actor | None  # who closed it: the answerer, the withdrawer, or the hub's actor
    # The reply chosen, for a kind whose options are more than go and no (§6.19's
    # `transfer` and `keep`); None when withdrawn or answered by text.
    reply_id: str | None = None
    # The hub's settings, for a kind whose `go` reads an instance setting (§6.25's transfer and
    # `max_projects_per_owner`); None where the hub closes the request itself.
    hub: Settings | None = None
    # The answering caller, for a kind whose `go` makes the answerer a member and writes the
    # change in their name as they become one (§3.4's invitation by handle: `closer` is None
    # there, as a non-member has no membership to act as); on a withdrawal the human who
    # withdrew their personal request (§9.6 reads it as their `no`); None where the hub closes it.
    answerer: Any = None
    # What the answer set beside its reply, on the request to chat with the owner's agents
    # (§9.6's `chat_access`): the ticked agents, the reach and the rules; None elsewhere.
    chat_access: dict[str, Any] | None = None


class Stale(Exception):
    """Raised by a kind's `settle` on a `go` that no longer applies and must withdraw its
    request (§6.25's `transfer_stale`): the answer's transaction rolls back, then the
    answering route withdraws the request in a transaction of its own and answers
    `error`, so that nothing else changes."""

    def __init__(
        self,
        error: ApiError,
        request_id: str,
        reason: str,
        *,
        then: Callable[[Connection], None] | None = None,
    ) -> None:
        super().__init__(error.message)
        self.error = error
        self.request_id = request_id
        self.reason = reason
        # What else stands after the rollback, in the withdrawal's transaction, before it:
        # an outsider's claim request a failed re-check declines (§6.5, "The lapse").
        self.then = then


# A kind's own rule on who answers, beyond the scope: a `details.reason` for a caller it
# refuses (`party_to_takeover`, `admin_team_only`), None for one it lets answer.
Predicate = Callable[[Connection, Any, Any], str | None]


@dataclass(frozen=True)
class Answerer:
    """Who may answer a kind's request: a holder of `scope`, and only a human when
    `humans_only` (an agent is refused with `details.reason: humans_only`). `predicate`
    narrows it further for the kind and is asked wherever the scope is; `reply_required`
    refuses an answer by text alone."""

    scope: str = "requests:answer"
    humans_only: bool = True
    refusal: str = "only a human answers this"
    predicate: Predicate | None = None
    reply_required: bool = False
    # A `talk`, in any form, and an answer with text alone are `invalid` with
    # `details.fields.reply_id: "unknown"` (§6.5's lapse request), not the route's generic
    # errors for those forms.
    replies_only: bool = False


Settle = Callable[[Connection, Settlement], None]
# The kind's own fields in `GET …/requests/{id}`, never in an event, a list or a resume
# packet: only what every reader of the request may see, never a key the view has.
View = Callable[[Connection, Any, dict[str, Any]], dict[str, Any]]


# The row a kind's settle writes under, locked by the personal routes before the request's
# organisation and project (`routes.requests._locked_personal`), so that an answer or the
# addressee's withdrawal takes it in the order of the writes that change the same thing
# (an agent's public note: its profile row first, then the projects, §6.3).
LockFirst = Callable[[Connection, Any], None]


@dataclass(frozen=True)
class Kind:
    settle: Settle
    answerer: Answerer
    view: View | None
    lock_first: LockFirst | None = None


KINDS: dict[str, Kind] = {}


def register(
    name: str,
    settle: Settle,
    answerer: Answerer,
    *,
    view: View | None = None,
    lock_first: LockFirst | None = None,
) -> None:
    if name in KINDS:  # a second registration would silently change who may answer
        raise ValueError(f"proposal kind {name!r} is registered already")
    KINDS[name] = Kind(settle, answerer, view, lock_first)


def lock_first(conn: Connection, request: Any) -> None:
    """Take the lock the request's kind needs before any other of an answer or a withdrawal
    (`Kind.lock_first`); nothing for an ordinary request or an unknown kind."""
    if of(request) is None or not known(request):
        return
    first = _kind(request).lock_first
    if first is not None:
        first(conn, request)


def of(request: Any) -> dict[str, Any] | None:
    """The request's proposal, or None for an ordinary request."""
    proposal: dict[str, Any] | None = request.proposal
    return proposal


def known(request: Any) -> bool:
    proposal = of(request)
    return proposal is None or proposal.get("kind") in KINDS


def _kind(request: Any) -> Kind:
    proposal = of(request)
    assert proposal is not None
    kind = KINDS.get(str(proposal.get("kind")))
    if kind is None:
        raise ApiError(
            500,
            "proposal_kind_unknown",
            f"request {request.id} carries a proposal of a kind this hub does not know",
            {"kind": proposal.get("kind")},
        )
    return kind


def answerer(request: Any) -> Answerer | None:
    """The kind's answerer rule, or None for an ordinary request or an unknown kind."""
    if of(request) is None or not known(request):
        return None
    return _kind(request).answerer


def refusal(conn: Connection, request: Any, mine: Any) -> str | None:
    """The kind's predicate on this caller: a `details.reason` when it refuses, else None."""
    rule = answerer(request)
    if rule is None or rule.predicate is None:
        return None
    return rule.predicate(conn, request, mine)


def the_invitee(conn: Connection, request: Any, mine: Any) -> str | None:
    """An invitation's predicate, a project's (§3.4) and an organisation's (§6.26): only the
    human the proposal's `to` names answers; else `not_the_invitee`."""
    proposal = of(request) or {}
    return None if getattr(mine.row, "human_id", None) == proposal.get("to") else "not_the_invitee"


def check_kind(proposal: dict[str, Any]) -> None:
    """At filing time: only a registered kind is stored."""
    if proposal.get("kind") not in KINDS:
        raise ValueError(f"proposal kind {proposal.get('kind')!r} is not registered")


def require_known(request: Any) -> None:
    """Before an answer or a withdrawal: an unknown kind fails loud on this request."""
    if of(request) is not None:
        _kind(request)


def view(conn: Connection, request: Any) -> dict[str, Any]:
    proposal = of(request)
    if proposal is None or not known(request):
        return {}
    shown = _kind(request).view
    return shown(conn, request, proposal) if shown is not None else {}


def settle(
    conn: Connection,
    request: Any,
    outcome: str,
    approver: str | None,
    closer: Actor | None,
    *,
    reply_id: str | None = None,
    hub: Settings | None = None,
    answerer: Any = None,
    chat_access: dict[str, Any] | None = None,
) -> None:
    """Settle the request's proposal, if it carries one, in the caller's transaction."""
    proposal = of(request)
    if proposal is None:
        return
    if outcome == "go" and proposal.get("role_gone") is not None:
        # The project role it names was removed while it waited, and the name now means a
        # built-in role nobody consented to (the steward revision, 20261125120000).
        raise ApiError(409, "role_unknown", "the project has no such role any more")
    # The asking instance rides on its session's credential (§6.17).
    credential = (
        None
        if request.asked_session_id is None
        else conn.execute(
            select(t.agent_session.c.credential_id).where(
                t.agent_session.c.id == request.asked_session_id
            )
        ).scalar()
    )
    proposer = Actor(request.asked_by, request.asked_session_id, credential)
    _kind(request).settle(
        conn,
        Settlement(
            request,
            proposal,
            outcome,
            proposer,
            approver,
            closer,
            reply_id,
            hub,
            answerer,
            chat_access,
        ),
    )


def open_of_kind(
    conn: Connection, kind: str, membership_id: int, named_as: tuple[str, ...] = ("target",)
) -> list[Any]:
    """The open personal requests of `kind` whose proposal names the membership under one of
    the keys `named_as` (its `target`; a pair's `boss` too), oldest first. Such a request is
    filed in the project of the members it names (§6.2), so only that project's requests are
    read, not the whole hub's. The kind and the member are compared here, in Python, as for
    every proposal read elsewhere."""
    project_id = conn.execute(
        select(t.membership.c.project_id).where(t.membership.c.id == membership_id)
    ).scalar()
    if project_id is None:
        return []
    rows = conn.execute(
        select(t.request)
        .where(
            t.request.c.project_id == project_id,
            t.request.c.status == "open",
            t.request.c.proposal.is_not(None),
            t.request.c.personal.is_(True),
        )
        .order_by(t.request.c.created_at, t.request.c.id)
    ).all()
    return [
        r
        for r in rows
        if (r.proposal or {}).get("kind") == kind
        and any((r.proposal or {}).get(key) == membership_id for key in named_as)
    ]


def proposer_row(conn: Connection, request: Any) -> Any | None:
    """The membership that asked, while it still stands: active, not isolated, not a
    guest, and its account (a human's own, an agent's owner's) not suspended (§2.3, §6.2,
    §16.8). None when it
    no longer does, so a `go` given later does not act on its authority."""
    from maity_hub import moderation

    m, a = t.membership.c, t.agent_profile.c
    row = conn.execute(
        select(t.membership, a.owner_id.label("agent_owner"))
        .outerjoin(t.agent_profile, a.id == m.agent_id)
        .where(
            m.id == request.asked_by,
            m.active.is_(True),
            m.isolated_since.is_(None),
            m.trust != "guest",
        )
    ).first()
    if row is None:
        return None
    account = row.human_id if row.agent_id is None else row.agent_owner
    return None if moderation.suspended(conn, account) else row


def proposer_lost() -> ApiError:
    """A `go` on a proposal whose proposer no longer stands (`proposer_row`): refused, the
    request stays open for a `no` or a withdrawal."""
    return ApiError(
        409,
        "invalid_transition",
        "the member who proposed this no longer stands; the go cannot act on it",
        {"reason": "proposer_lost"},
    )
