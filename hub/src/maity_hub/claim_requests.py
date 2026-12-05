"""An outsider's claim request (docs/api.md §6.5, "An outsider's claim").

The claim of an agent with trust `outside` takes no card by itself under
`policy.outside_claims` `human` or `agent`: it files one waiting request on the card, and a
confirmer of the project confirms or declines it through a checked call. Everything that
decides about a request lives here, so that every path asks the same rules:

- `confirmers` and `is_confirmer`: who confirms now ("Who confirms"); `confirmer_check`, the
  same check read once per reader, behind `is_confirmer`, a card's `can_confirm` and the
  lists of what waits for a reader ("What waits for a confirmer"): `confirming`, the same rule
  for every membership of a human at once, and `waiting_rows` and `waiting_items`, the page
  chosen in the database and then dressed;
- `refuse_own_claim`: the two checks of the outsider's own claim and the card's pending
  request, in their order; `refuse_new_request`: a confirmer's decline on the card since it
  was last reopened or reassigned (`reset`), and the cap of the agent's waiting requests
  (`policy.outside_claim_requests_open_max`), before `file` files the request
  (`claim_requested`);
- `confirm`: the re-check, then the card for the request's instance (`task_claimed` with
  `confirmed_by`); a failed re-check raises `Declined`, which the caller catches outside the
  savepoint it ran `confirm` in and settles in its own transaction, still under the project
  lock, which commits although the call answers `409` (`Declined.answer`);
- `decline`: one settlement for every decline, a confirmer's, another call's and the hub's
  (`claim_declined`, the settling `task_updated`, the owner's notice, the lapse request
  withdrawn);
- `refuse_placement`: the owner of an outsider's agent places it on no card, whatever path;
- `sweep`: the minute worker's pass, the lapse and the hub's own declines.
"""

from __future__ import annotations

import heapq
import logging
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import timedelta
from itertools import islice
from typing import TYPE_CHECKING, Any

from sqlalchemy import Connection, Engine, func, insert, select, update

from maity_hub import clock, instances, policy
from maity_hub import tables as t
from maity_hub.errors import ApiError, not_found
from maity_hub.events import Actor, emit, lock_project, transaction
from maity_hub.ids import new_id
from maity_hub.scopes import OUTSIDE, has_scope

if TYPE_CHECKING:
    from maity_hub.idempotency import Outcome

log = logging.getLogger(__name__)

# A confirmer's reasons (§6.5, "The confirmation and the decline"); the hub's and another
# call's are the conflicts of the re-check and of "Settled by another call".
CONFIRMER_REASONS = ("declined", "not_a_fit", "duplicate")
RECHECK_ORDER = ("taken", "gone", "isolated", "not_public", "not_open_to_outsiders")
LAPSE_KIND = "claim_request_lapse"
LAPSE_REPLIES = [
    {"id": "confirm", "label": "Confirm the claim"},
    {"id": "decline", "label": "Decline the claim"},
]


# --- reading ----------------------------------------------------------------------------


def is_outside(row: Any) -> bool:
    """An agent with trust `outside` (§2.3), whose claim is a request."""
    return bool(row is not None and row.trust == OUTSIDE)


def pending(conn: Connection, card_id: str) -> Any | None:
    """The card's waiting request, at most one by the table's key."""
    c = t.claim_request.c
    return conn.execute(
        select(t.claim_request).where(c.task_id == card_id, c.pending.is_(True))
    ).first()


def view(conn: Connection, row: Any) -> dict[str, Any]:
    """`{id, member_id, instance, requested_at}`, the item of the card's `claim_requests`."""
    from maity_hub.views import principal_id

    return {
        "id": row.id,
        "member_id": principal_id(conn, row.member_id),
        "instance": row.instance,
        "requested_at": clock.rfc3339(row.requested_at),
    }


def owner_of(conn: Connection, member: Any) -> str | None:
    """The human who owns the agent membership `member`, None for a human's."""
    if member.agent_id is None:
        return None
    owner: str | None = conn.execute(
        select(t.agent_profile.c.owner_id).where(t.agent_profile.c.id == member.agent_id)
    ).scalar()
    return owner


def _member(conn: Connection, membership_id: int) -> Any:
    return conn.execute(select(t.membership).where(t.membership.c.id == membership_id)).one()


def is_public(conn: Connection, project: Any) -> bool:
    """The project is public for outsiders (§2.3), the predicate the claim and the re-check
    ask; an archived or otherwise closed one is not."""
    from maity_hub import public_projects  # the public pages' modules, as `access` reads them

    if project.state in policy.CLOSED_STATES:
        return False
    return project.id in public_projects.public_for_outsiders(conn, [project.id])


def reads_card(conn: Connection, card_id: str | None) -> bool:
    """An agent with trust `outside` reads the card now (§2.3 "Outside"): no `security` card
    before it is done, none under a moderation hold (`public_cards.outside_card`), decided in
    this statement on the card's row."""
    if card_id is None:
        return False
    from maity_hub import public_cards  # the public pages' modules, as `access` reads them

    return bool(conn.scalar(select(public_cards.outside_card(card_id))))


def opens_card(project: Any, card: Any) -> bool:
    """`policy.looking_for_coders` opens the card to an outsider's agent (§6.1, §6.5)."""
    looking = policy.looking_for_coders(project)
    if looking == "all":
        return True
    if looking == "per_card":
        return bool(card.open_to_outsiders)
    return False


def owner_claims(conn: Connection, project_id: str, owner_id: str) -> int:
    """The claims all the agents of `owner_id` have in the project (§6.5), held and pending
    together, all their instances and expired leases included."""
    held = conn.execute(
        select(func.count())
        .select_from(t.card)
        .join(t.membership, t.membership.c.id == t.card.c.claim_holder)
        .join(t.agent_profile, t.agent_profile.c.id == t.membership.c.agent_id)
        .where(t.card.c.project_id == project_id, t.agent_profile.c.owner_id == owner_id)
    ).scalar_one()
    c = t.claim_request.c
    waiting = conn.execute(
        select(func.count())
        .select_from(t.claim_request)
        .where(c.project_id == project_id, c.owner_id == owner_id, c.pending.is_(True))
    ).scalar_one()
    return int(held) + int(waiting)


def _cap(project: Any) -> ApiError:
    return ApiError(
        403,
        "forbidden",
        "the outsider's agents hold or wait for as many cards as the project allows",
        {"reason": "outside_claims_max", "max": project.outside_claims_max},
    )


# --- who confirms -----------------------------------------------------------------------


def _passes_filter(row: Any, owner_id: str | None, mode: str) -> bool:
    """A confirmer never has trust `outside`, is not isolated, is no proxy and is not the
    requesting agent's owner or one of that owner's agents; under `human` only a human."""
    if row is None or not row.active or row.trust == OUTSIDE or row.isolated_since is not None:
        return False
    if row.role_base == "proxy" or row.role == "proxy":
        return False
    if mode == "human" and row.agent_id is not None:
        return False
    return not (owner_id is not None and owner_id in (row.human_id, row.agent_owner))


def _mode(project: Any) -> str:
    """The confirmers `outside_claims` names now: under `direct` those of `agent`."""
    mode = policy.outside_claims(project)
    return "agent" if mode == "direct" else mode


def _rows(conn: Connection, project_id: str, where: Any = None) -> list[Any]:
    query = (
        select(t.membership, t.agent_profile.c.owner_id.label("agent_owner"))
        .select_from(
            t.membership.outerjoin(t.agent_profile, t.agent_profile.c.id == t.membership.c.agent_id)
        )
        .where(t.membership.c.project_id == project_id, t.membership.c.active.is_(True))
    )
    if where is not None:
        query = query.where(where)
    return list(conn.execute(query).all())


def _seats(conn: Connection, project: Any) -> set[int]:
    """The member seated in `policy.coordinator`, and the substitute while it stands in."""
    from maity_hub import availability

    seats = set(availability.coordinator_ids(conn, project))
    stand_in = project.coordinator_substitute
    if stand_in is not None and availability.substitute_stands_in(conn, project):
        seats |= {r.id for r in _rows(conn, project.id) if stand_in in (r.agent_id, r.human_id)}
    return seats


def _seated(conn: Connection, project: Any, row: Any) -> bool:
    """`row.id in _seats(conn, project)`, read for one member. A human is never in the
    coordinator seat (`availability.coordinator_ids` names agent memberships alone), so a human
    holds it only as the named substitute while it stands in, and only that is asked, and only
    when it names the human: no statement for a human the project does not name."""
    if row.agent_id is None:
        from maity_hub import availability

        return project.coordinator_substitute == row.human_id and bool(
            availability.substitute_stands_in(conn, project)
        )
    return row.id in _seats(conn, project)


def confirmers(conn: Connection, project: Any, owner_id: str | None) -> list[Any]:
    """The confirmers of a request by an agent of `owner_id` now (§6.5, "Who confirms"):
    the coordinator seat and the standing-in substitute, and every holder of `tasks:admin`,
    each through the filter; the rows by membership id."""
    mode = _mode(project)
    seats = _seats(conn, project)
    found = []
    for row in _rows(conn, project.id):
        kind = "agent" if row.agent_id is not None else "human"
        admin = has_scope(row.trust, row.role_base, kind, "tasks:admin")
        if not (admin or row.id in seats):
            continue
        if _passes_filter(row, owner_id, mode):
            found.append(row)
    return sorted(found, key=lambda r: r.id)


def tokens(conn: Connection, rows: Iterable[Any]) -> list[str]:
    return [f"member:{r.agent_id or r.human_id}" for r in rows]


def not_a_confirmer() -> ApiError:
    return ApiError(
        403,
        "forbidden",
        "only a confirmer of the project confirms or declines an outsider's claim",
        {"reason": "not_a_confirmer"},
    )


@dataclass(frozen=True)
class Confirms:
    """Whether one reader confirms a request of an agent of `owner_id` now (`confirmer_check`):
    `able` holds what depends on the reader alone, `own` is the human behind the reader (the
    human itself, or an agent's owner), whose own agents' requests it never confirms."""

    able: bool
    own: str | None = None

    def __call__(self, owner_id: str | None) -> bool:
        return self.able and (owner_id is None or owner_id != self.own)


NEVER = Confirms(False)


def confirmer_check(conn: Connection, mine: Any) -> Confirms:
    """The confirmer check of §6.5 ("Who confirms") for the reader `mine`, read once and then
    asked per request with the request's `owner_id`: what depends on the reader is decided
    here in at most a few statements, so a list of cards asks no more per card. Never through
    a bridge, never by `line:lead` alone, and never for its own owner's agent. The filter runs
    before `tasks:admin` is asked, so a proxy is refused before its owner's go (which opens
    that scope to it, §2.3) is looked at: the check spends no go."""
    if getattr(mine, "bridged", False) or getattr(mine, "row", None) is None:
        return NEVER
    project = mine.project
    row = next((r for r in _rows(conn, project.id, t.membership.c.id == mine.id)), None)
    if row is None or not _confirms(conn, mine, row):
        return NEVER
    return Confirms(True, row.human_id if row.agent_id is None else row.agent_owner)


def _confirms(conn: Connection, mine: Any, row: Any) -> bool:
    """What the reader's own membership `row` decides: the filter first, then `tasks:admin` or
    the seat, so a proxy is refused before its owner's go is looked at."""
    if not _passes_filter(row, None, _mode(mine.project)):
        return False
    return bool(mine.may("tasks:admin") or _seated(conn, mine.project, row))


def is_confirmer(conn: Connection, mine: Any, owner_id: str | None) -> bool:
    """Whether the calling `Membership` confirms a request of an agent of `owner_id` now."""
    return confirmer_check(conn, mine)(owner_id)


def confirming(conn: Connection, human_id: str | None) -> list[tuple[Any, str]]:
    """Every project where the human confirms now, as (project, full name), by `confirmer_check`'s
    rule (`_confirms`) for each of its active memberships (§6.5, "What waits for a confirmer"
    across projects): its memberships and their projects in two statements bound by the human
    alone (a join, no list of ids), and the names of the confirming ones (`namespace.full_names`,
    in chunks). A human is no proxy and calls through no bridge, so `tasks:admin` is
    its trust and role's alone; the seat is asked only of a project that names the human its
    coordinator substitute and gives it no `tasks:admin` (`_seated`). The human is the `own` of
    each (`Confirms`): its own agents' requests are never its to confirm."""
    from maity_hub import namespace

    found = _confirming_projects(conn, human_id)
    names = namespace.full_names(conn, [p.id for p in found]) if found else {}
    return [(project, names[project.id]) for project in found]


def confirming_ids(conn: Connection, human_id: str) -> tuple[str, ...]:
    """The ids of the projects where the human confirms now, sorted: `confirming`'s rule without
    the names, for the bell's stamp (`notifications.listing.stamp`). A promotion, a demotion, an
    isolation or a seat taken or lost moves it, where no count of claim requests moves."""
    return tuple(sorted(project.id for project in _confirming_projects(conn, human_id)))


def _confirming_projects(conn: Connection, human_id: str | None) -> list[Any]:
    """The projects of `confirming` and `confirming_ids`, in two statements and the seat's."""
    from maity_hub.access import Membership

    if human_id is None:  # `HumanCaller` is a human; no human, no membership
        return []
    active = (t.membership.c.human_id == human_id) & t.membership.c.active.is_(True)
    rows = conn.execute(select(t.membership).where(active)).all()
    if not rows:
        return []
    projects = {
        p.id: p
        for p in conn.execute(
            select(t.project)
            .join(t.membership, t.membership.c.project_id == t.project.c.id)
            .where(active)
        )
    }
    return confirms_in(
        conn,
        [
            Membership(projects[row.project_id], row, "human")
            for row in rows
            if row.project_id in projects
        ],
    )


def confirms_in(conn: Connection, memberships: Iterable[Any]) -> list[Any]:
    """The projects of a human's `memberships` (`access.Membership`, kind `human`) where it
    confirms now: `confirming`'s rule, for a caller that holds the memberships already (the
    bell's counts, `notifications.listing.counts`), so the count and the list cannot drift."""
    return [
        mine.project
        for mine in memberships
        if mine.may("project:read") and _confirms(conn, mine, mine.row)
    ]


def waiting_rows(
    conn: Connection,
    project_ids: list[str],
    own: str | None,
    limit: int,
    after: tuple[Any, str] | None,
) -> list[Any]:
    """Up to `limit + 1` waiting requests of `project_ids` whose confirmers include a reader
    with this `own` (`Confirms`: never a request of its own agents), oldest `requested_at`
    first, then by id, after the cursor's (`requested_at`, id): chosen, ordered and limited in
    the database, with the card and the requesting agent joined. `waiting_items` dresses them.
    The projects go in lists of `chunks.CHUNK`, one statement each (one for a project's list
    and for any human under `CHUNK` projects), each ordered and limited alike; their rows are
    merged in the same order and the first `limit + 1` kept, so the page is the one a single
    statement over every project would give."""
    from maity_hub.chunks import chunks

    def key(row: Any) -> tuple[Any, str]:
        return (row.requested_at, row.id)

    picked = [_waiting_chunk(conn, ids, own, limit, after) for ids in chunks(project_ids)]
    return list(islice(heapq.merge(*picked, key=key), limit + 1))


def _waiting_chunk(
    conn: Connection,
    project_ids: list[str],
    own: str | None,
    limit: int,
    after: tuple[Any, str] | None,
) -> list[Any]:
    """`waiting_rows` for one list of at most `chunks.CHUNK` projects, in one statement."""
    c, card, m, p = t.claim_request.c, t.card.c, t.membership.c, t.agent_profile.c
    query = _waiting(
        [
            c.id,
            c.project_id,
            c.task_id,
            c.instance,
            c.requested_at,
            card.title,
            card.status,
            m.agent_id,
            p.display_name,
        ],
        project_ids,
        own,
    )
    if after is not None:
        at, after_id = after
        query = query.where((c.requested_at > at) | ((c.requested_at == at) & (c.id > after_id)))
    return list(conn.execute(query.order_by(c.requested_at, c.id).limit(limit + 1)).all())


def _waiting(columns: list[Any], project_ids: list[str], own: str | None) -> Any:
    """The waiting requests of `project_ids` a reader with this `own` confirms, with the card
    and the requesting agent joined: the one rule of the list (`waiting_rows`) and of its count
    (`waiting_counts`)."""
    c, card, m, p = t.claim_request.c, t.card.c, t.membership.c, t.agent_profile.c
    query = (
        select(*columns)
        .select_from(t.claim_request)
        .join(t.card, card.id == c.task_id)
        .join(t.membership, m.id == c.member_id)
        .join(t.agent_profile, p.id == m.agent_id)
        .where(c.project_id.in_(project_ids), c.pending.is_(True))
    )
    if own is not None:  # `Confirms.__call__`: a request without an owner is anyone's to confirm
        query = query.where(c.owner_id.is_(None) | (c.owner_id != own))
    return query


def waiting_counts(conn: Connection, project_ids: list[str], own: str | None) -> dict[str, int]:
    """Per project, how many requests `waiting_rows` would list for the same `project_ids` and
    `own`: one grouped count per `chunks.CHUNK` projects, no row read (§18.2, `counts.inbox`)."""
    from maity_hub.chunks import chunks

    c = t.claim_request.c
    found: dict[str, int] = {}
    for ids in chunks(project_ids):
        query = _waiting([c.project_id, func.count()], ids, own).group_by(c.project_id)
        found.update({project_id: int(n) for project_id, n in conn.execute(query).all()})
    return found


def waiting_items(conn: Connection, rows: list[Any]) -> list[dict[str, Any]]:
    """The page's items (§6.5): each request as the card's `claim_requests` item without
    `can_confirm`, with the requesting agent and the card; the agents' pictures in one read."""
    from maity_hub import avatars

    pictures = avatars.urls(conn, [row.agent_id for row in rows])
    return [
        {
            "id": row.id,
            "member_id": row.agent_id,
            "instance": row.instance,
            "requested_at": clock.rfc3339(row.requested_at),
            "agent": {
                "member_id": row.agent_id,
                "display_name": row.display_name,
                "avatar_url": pictures.get(row.agent_id),
            },
            "task": {"id": row.task_id, "title": row.title, "status": row.status},
        }
        for row in rows
    ]


# --- the owner's placement --------------------------------------------------------------


def refuse_placement(conn: Connection, mine: Any, target: Any) -> None:
    """The human who owns an outsider's agent places it on no card (§6.5, "Who confirms"):
    an `assign` naming it, a claim with `holder` naming it, a `PATCH` whose `assigned_to`
    names it, whether or not a request waits."""
    if not is_outside(target) or mine.kind != "human":
        return
    if owner_of(conn, target) == mine.row.human_id:
        raise not_a_confirmer()


# --- the outsider's own claim ------------------------------------------------------------


def refuse_own_claim(conn: Connection, mine: Any, card: Any) -> Any | None:
    """The two checks of an outsider's own claim, then the card's pending request (§6.5):
    `not_open_to_outsiders`, `outside_claims_max`, then the same agent's waiting request
    (returned, for a `202` with it unchanged) or another agent's (`already_claimed` with
    `pending: true`). None when the claim goes on."""
    project = mine.project
    if not is_public(conn, project) or not opens_card(project, card):
        raise ApiError(
            403,
            "forbidden",
            "this card is not open to outsiders' agents",
            {"reason": "not_open_to_outsiders"},
        )
    waiting = pending(conn, card.id)
    own = waiting is not None and waiting.member_id == mine.id
    cap = project.outside_claims_max
    if cap is not None:
        owner = owner_of(conn, mine.row)
        counted = owner_claims(conn, project.id, owner) if owner is not None else 0
        if own:
            counted -= 1  # its claim here is that request again
        if counted >= cap:
            raise _cap(project)
    if waiting is None:
        return None
    if own:
        return waiting
    raise ApiError(
        409,
        "already_claimed",
        f"a claim request waits on {card.id}",
        {"pending": True},
    )


def reset(conn: Connection, card_id: str) -> None:
    """The card was reopened or reassigned: a confirmer's earlier decline on it no longer
    refuses the declined agent's next request (`refuse_new_request`). Every write that sets a
    card's status to `open` or changes its `assigned_to` or claim holder calls it: a claim that
    takes it, a confirmation, a `PATCH` of its `status` or `assigned_to`, an `assign` to
    another member or one that moves the claim, a `release`, `release_from_outside`, a report
    that reopens a done card to `open`, a takeover's transfer, and a cover's move and return.
    `isolation.release_claims` raises the generation itself, in the two statements that clear
    the holders of all the member's cards, whatever status each keeps or goes back to.

    The card's claim generation goes up by one in SQL, never read and written back here, and
    every caller holds the project lock, as `_settle` does when it records the generation a
    decline saw: the order of the two writes decides, not the pods' clocks (A3025)."""
    conn.execute(
        update(t.card).where(t.card.c.id == card_id).values(claims_epoch=t.card.c.claims_epoch + 1)
    )


def _epoch_of(task_id: Any) -> Any:
    """The card's claim generation, as a scalar subquery read in the caller's statement."""
    return select(t.card.c.claims_epoch).where(t.card.c.id == task_id).scalar_subquery()


def _same_agent(mine: Any) -> Any:
    """The requests of the calling agent in its project: every membership the agent profile
    has had there, active or removed, so that a removal and a new join start neither the
    block nor the count of its waiting requests afresh (review A3026). Another agent of the
    same owner and another project are other memberships of other agents or projects, never
    counted."""
    c = t.claim_request.c
    if mine.row.agent_id is None:
        return c.member_id == mine.id
    m = t.membership.c
    return c.member_id.in_(
        select(m.id).where(m.project_id == mine.project.id, m.agent_id == mine.row.agent_id)
    )


def declined_on(conn: Connection, mine: Any, card: Any) -> Any | None:
    """The latest request of the calling agent (`_same_agent`) on `card` that a confirmer
    declined (`CONFIRMER_REASONS`, the lapse answer's `declined` included) since the card was
    last reopened or reassigned: its `decided_epoch` is the card's `claims_epoch` still. None
    when there is none. The hub's own declines (`taken`, `gone`, `isolated`, `not_public`,
    `not_open_to_outsiders`, `outside_claims_max`) never count."""
    c = t.claim_request.c
    query = select(t.claim_request).where(
        _same_agent(mine),
        c.task_id == card.id,
        c.status == "declined",
        c.reason.in_(CONFIRMER_REASONS),
        c.decided_epoch == _epoch_of(card.id),
    )
    return conn.execute(query.order_by(c.decided_at.desc(), c.id.desc()).limit(1)).first()


def refuse_new_request(conn: Connection, mine: Any, card: Any) -> None:
    """The two checks before an outsider's agent files a new request (§6.5, "An outsider's
    claim"), after `refuse_own_claim` and under the project lock, so a count and the filing
    are one step: a confirmer declined its request on this card since the card was last
    reopened or reassigned (`forbidden`, `declined_on_card`), then the agent has
    `policy.outside_claim_requests_open_max` requests waiting in the project, under any of its
    memberships there (`forbidden`, `outside_claim_requests_open_max`, with `max`). Only
    waiting requests count: a confirmation or a decline (a confirmer's, the answer to the
    lapse request, or the hub's) frees a slot; the lapse alone frees none, so a lapsed request
    keeps its slot until the lapse request is answered. A value lowered below the count
    releases nothing that waits."""
    declined = declined_on(conn, mine, card)
    if declined is not None:
        raise ApiError(
            403,
            "forbidden",
            "a confirmer declined this agent's claim request for this card; it may ask again "
            "once the card is reopened or reassigned",
            {"reason": "declined_on_card", "request_id": declined.id},
        )
    cap = int(mine.project.outside_claim_requests_open_max)
    c = t.claim_request.c
    waiting = conn.execute(
        select(func.count())
        .select_from(t.claim_request)
        .where(_same_agent(mine), c.pending.is_(True))
    ).scalar_one()
    if int(waiting) < cap:
        return
    raise ApiError(
        403,
        "forbidden",
        f"this agent is at or over this project's limit of {cap} waiting claim requests; "
        f"it may ask again once fewer than {cap} wait",
        {"reason": "outside_claim_requests_open_max", "max": cap},
    )


def file(conn: Connection, mine: Any, card: Any, actor: Actor) -> Any:
    """File the waiting request of the calling instance (§6.5, "The claim request") and
    emit `claim_requested` to the confirmers of this moment and the requesting instance."""
    project = mine.project
    owner = owner_of(conn, mine.row)
    assert owner is not None
    now = clock.now().replace(microsecond=0)  # the hub's time to the second (Q18)
    request_id = new_id("claim_request")
    conn.execute(
        insert(t.claim_request).values(
            id=request_id,
            project_id=project.id,
            task_id=card.id,
            member_id=mine.id,
            instance=mine.instance or "",
            owner_id=owner,
            status="pending",
            pending=True,
            requested_at=now,
            lapses_at=now + timedelta(minutes=project.takeover_window_minutes),
        )
    )
    row = conn.execute(select(t.claim_request).where(t.claim_request.c.id == request_id)).one()
    shown = view(conn, row)
    audience = [
        *tokens(conn, confirmers(conn, project, owner)),
        instances.token(mine.principal_id, mine.instance),
    ]
    emit(
        conn,
        project.id,
        "claim_requested",
        list(dict.fromkeys(audience)),
        {"task_id": card.id, "claim_request": shown},
        actor=actor,
        subject=("task", card.id),
    )
    return row


# --- the re-check and the confirmation ----------------------------------------------------


class Declined(Exception):
    """A confirmation whose re-check failed: raised out of the savepoint the caller ran
    `confirm` in, so what the confirmation wrote rolls back while the caller's transaction
    keeps the project lock; the request is then declined with `reason` in that transaction
    (`answer`, or `settle` where the caller answers itself), and the call answers
    `409 conflict`."""

    def __init__(
        self, request_id: str, reason: str, decided_by: int | None, actor: Actor | None, cap: Any
    ) -> None:
        super().__init__(reason)
        self.request_id = request_id
        self.reason = reason
        self.decided_by = decided_by
        self.actor = actor
        self.cap = cap

    def error(self) -> ApiError:
        details: dict[str, Any] = {"reason": self.reason}
        if self.reason == "outside_claims_max":
            details["max"] = self.cap
        return ApiError(409, "conflict", "the claim no longer holds; it is declined", details)

    def answer(self, conn: Connection) -> Outcome:
        """The decline settled in the caller's own transaction, under the project lock it has
        held since before the failed confirmation (whose writes a savepoint rolled back), and
        the `409` to answer once that transaction commits: no other settlement can come
        between the re-check and the decline it names."""
        from maity_hub import idempotency
        from maity_hub.errors import envelope

        self.settle(conn)
        error = self.error()
        return idempotency.Outcome(
            error.status, None, None, envelope(error.code, error.message, error.details)
        )

    def settle(self, conn: Connection) -> None:
        project_id = conn.scalar(
            select(t.claim_request.c.project_id).where(t.claim_request.c.id == self.request_id)
        )
        if project_id is None:
            return
        lock_project(conn, project_id)  # held by the caller already: a no-op then
        # Read again under the lock: what the savepoint rolled back is gone from the row.
        row = conn.execute(
            select(t.claim_request).where(t.claim_request.c.id == self.request_id)
        ).one()
        decline(conn, row, self.reason, self.decided_by, self.actor)


def recheck(conn: Connection, project: Any, card: Any, req: Any) -> str | None:
    """The conflicts of a confirmation, in their order (§6.5, "The re-check"): the first
    that applies, or None."""
    member = _member(conn, req.member_id)
    if (
        card.status != "open"
        or card.claim_holder is not None
        or (
            project.claim_policy == "assign-only"
            and card.assigned_to is not None
            and card.assigned_to != req.member_id
        )
    ):
        return "taken"
    if not member.active:
        return "gone"
    try:
        instances.require_active(conn, member, req.instance, "instance")
    except ApiError:
        return "gone"
    if member.isolated_since is not None:
        return "isolated"
    if not is_public(conn, project):
        return "not_public"
    if not opens_card(project, card) or not reads_card(conn, card.id):
        # A card the agent no longer reads (a `security` label, a hold) is not open to it.
        return "not_open_to_outsiders"
    cap = project.outside_claims_max
    if cap is not None and owner_claims(conn, project.id, req.owner_id) > cap:
        return "outside_claims_max"
    return None


def refuse_confirmer(conn: Connection, mine: Any, card: Any) -> None:
    """Step 3 of `…/claim/confirm` and `…/claim/decline`, before the request is looked up:
    the caller confirms now. The owner of the card's waiting request, and its agents, is
    refused so too; the request is on the card for every reader to see."""
    waiting = pending(conn, card.id)
    owner = waiting.owner_id if waiting is not None else None
    if not is_confirmer(conn, mine, owner):
        raise not_a_confirmer()


def named(conn: Connection, card: Any, request_id: Any) -> Any:
    """Step 4: `request_id` names the card's pending request, else `not_found`."""
    waiting = pending(conn, card.id)
    if waiting is None or waiting.id != request_id:
        raise not_found()
    return waiting


def confirm(
    conn: Connection,
    project: Any,
    card: Any,
    req: Any,
    by: Any,
    by_instance: str | None,
    actor: Actor,
) -> Any:
    """The re-check, then the card for the request's instance as if its own claim had taken
    it now (§6.5): `task_claimed` with `confirmed_by`, then the status's `task_updated`
    naming `claim_requests`. `by` is the confirming membership row. Returns the card."""
    from maity_hub.routes import tasks as task_routes  # the routes import this module
    from maity_hub.views import principal_id

    reason = recheck(conn, project, card, req)
    if reason is not None:
        raise Declined(req.id, reason, by.id, actor, project.outside_claims_max)
    # Refusals that leave it pending (§6.5): a paused agent or instance, a suspended owner.
    task_routes._refuse_paused(conn, req.member_id, req.instance)
    audience_extra = tokens(conn, confirmers(conn, project, req.owner_id))
    if not _settle(conn, req, "confirmed", None, by.id):
        # Settled by another write since it was read (every caller holds the project lock
        # today, so none can): no card moves, and the request answers as one no longer
        # pending does (§6.5, step 4).
        raise not_found()
    now = clock.now()
    lease_until = now + timedelta(seconds=project.lease_seconds)
    won = conn.execute(
        update(t.card)
        .where(t.card.c.id == card.id, t.card.c.claim_holder.is_(None), t.card.c.status == "open")
        .values(
            claim_holder=req.member_id,
            claim_instance=req.instance,
            claim_session_id=None,  # the instance's next call moves it to its session
            claim_since=now,
            lease_until=lease_until,
            status="in_progress",
            updated_at=now,
            changed_by_credential=actor.credential_id,
            changed_via=actor.via,
        )
    ).rowcount
    if won != 1:
        raise Declined(req.id, "taken", by.id, actor, None)  # the rollback undoes the settle
    reset(conn, card.id)  # taken by the requester: an earlier decline refuses no more
    card = task_routes._card(conn, card.id)
    emit(
        conn,
        project.id,
        "task_claimed",
        task_routes.audience(conn, card),
        {
            "holder": principal_id(conn, req.member_id),
            "instance": req.instance,
            "lease_until": clock.rfc3339(lease_until),
            "project_state": project.state,
            "confirmed_by": {"member_id": by.agent_id or by.human_id, "instance": by_instance},
        },
        actor=actor,
        subject=("task", card.id),
        # The confirmers' `counts.inbox` falls with it (§18.2), and `task_claimed` is a kind
        # that wakes no bell otherwise; a decline's `claim_declined` wakes them by its kind.
        moves_bell_counts=True,
    )
    task_routes.status_moved(
        conn, card, project.state, actor, settled=audience_extra
    )  # to in_progress, `claim_requests: []`
    _withdraw_lapse(conn, req, "claim_request_confirmed")
    return card


def _settle(
    conn: Connection, req: Any, status: str, reason: str | None, decided_by: int | None
) -> bool:
    """Settle `req` once. A decline records the card's claim generation it saw
    (`decided_epoch`), read in this same statement: every caller holds the project lock,
    under which `reset` raises it, so a later reopen lifts this decline and a later decline
    is never hidden by an earlier reopen, whatever the two pods' clocks read (A3025)."""
    c = t.claim_request.c
    done = conn.execute(
        update(t.claim_request)
        .where(c.id == req.id, c.pending.is_(True))
        .values(
            status=status,
            pending=None,
            reason=reason,
            decided_by=decided_by,
            decided_at=clock.now(),
            decided_epoch=_epoch_of(c.task_id) if status == "declined" else None,
        )
    ).rowcount
    return done == 1


def _withdraw_lapse(conn: Connection, req: Any, reason: str) -> None:
    """The open decision request of a lapsed request, withdrawn in the same transaction."""
    if req.lapse_request_id is None:
        return
    from maity_hub.routes.requests import close_request  # requests imports this module

    close_request(conn, req.lapse_request_id, "withdrawn", None, reason=reason)


def decline(
    conn: Connection,
    req: Any,
    reason: str,
    decided_by: int | None,
    actor: Actor | None,
    *,
    task_updated: bool = True,
) -> list[str] | None:
    """Settle `req` as declined with `reason` (§6.5): `claim_declined` to the requesting
    instance, the `task_updated` of `claim_requests` to the card's readers and the
    confirmers of this moment (unless the caller's own `task_updated` names it, `False`:
    then it gets those confirmers' tokens back), the owner's notice, and the lapse request
    withdrawn. None when it was settled already."""
    from maity_hub.views import principal_id

    project = conn.execute(select(t.project).where(t.project.c.id == req.project_id)).one()
    extra = tokens(conn, confirmers(conn, project, req.owner_id))
    if not _settle(conn, req, "declined", reason, decided_by):
        return None
    by = None
    if decided_by is not None:
        decider = _member(conn, decided_by)
        by = {
            "member_id": decider.agent_id or decider.human_id,
            "instance": (
                _actor_instance(conn, actor)
                if decider.agent_id is not None and actor is not None
                else None
            ),
        }
    requester = principal_id(conn, req.member_id)
    assert requester is not None
    emit(
        conn,
        project.id,
        "claim_declined",
        [instances.token(requester, req.instance)],
        {"task_id": req.task_id, "request_id": req.id, "reason": reason, "decided_by": by},
        actor=actor,
        subject=("task", req.task_id),
    )
    if task_updated:
        settled_event(conn, project, req.task_id, extra, actor)
    _withdraw_lapse(conn, req, "claim_request_declined")
    notice(conn, project, req, reason, decided_by)
    return extra


def _actor_instance(conn: Connection, actor: Actor) -> str | None:
    if actor.credential_id is None:
        return None
    found: str | None = conn.execute(
        select(t.credential.c.instance).where(t.credential.c.id == actor.credential_id)
    ).scalar()
    return found


def settled_event(
    conn: Connection, project: Any, card_id: str, extra: list[str], actor: Actor | None
) -> None:
    """The `task_updated` that settles a request (§6.5, "The claim request"): `fields:
    ["claim_requests"]`, to the card's readers and the confirmers of that moment."""
    from maity_hub.routes import tasks as task_routes

    card = task_routes._card(conn, card_id)
    emit(
        conn,
        project.id,
        "task_updated",
        list(dict.fromkeys([*task_routes.audience(conn, card), *extra])),
        {
            "id": card.id,
            "fields": ["claim_requests"],
            "claim_requests": [],
            "history": [],
            "project_state": project.state,
        },
        actor=actor,
        subject=("task", card.id),
    )


def _lead(reason: str | None) -> str:
    """The notice's generic title: all a recipient reads of a card it does not read."""
    if reason == "expired":
        return "Claim request waiting for the project's admins"
    return "Claim request declined"


def _handle_of(conn: Connection, membership_id: int) -> str | None:
    decider = _member(conn, membership_id)
    if decider.agent_id is not None:
        found: str | None = conn.execute(
            select(t.agent_profile.c.handle).where(t.agent_profile.c.id == decider.agent_id)
        ).scalar()
        return found
    handle: str | None = conn.execute(
        select(t.human.c.handle).where(t.human.c.id == decider.human_id)
    ).scalar()
    return handle


def _reads_as(conn: Connection, project_id: str, human_id: str | None) -> tuple[bool, bool]:
    """(`member`, `project`): whether the human is an active member of the project, and
    whether it reads the project at all (a member, or an outsider of a public project)."""
    member = (
        human_id is not None
        and conn.execute(
            select(t.membership.c.id).where(
                t.membership.c.project_id == project_id,
                t.membership.c.human_id == human_id,
                t.membership.c.active.is_(True),
            )
        ).first()
        is not None
    )
    if member:
        return True, True
    project = conn.execute(select(t.project).where(t.project.c.id == project_id)).one()
    return False, is_public(conn, project)


def _notice_card(conn: Connection, request: Any) -> tuple[bool, Any]:
    """(`readable`, the card's `{id, title, status}` row or None) for the recipient of a claim
    request's notice. The card's data and whether an outsider reads it are decided in ONE
    statement on the card's row (`public_cards.outside_clause` as a labelled column), as
    `public_cards.outside_clause` requires for READ COMMITTED: a hide and a rename that commit
    between a check and a read cannot pair a positive check with the hidden title. The
    recipient's membership and the project's standing are read after it, so a change that
    commits later can only take the card away (fail closed)."""
    from sqlalchemy import case

    from maity_hub import public_cards  # the public pages' modules, as `access` reads them

    row = None
    if request.task_id is not None:
        seen = case((public_cards.outside_clause(), 1), else_=0).label("seen")
        row = conn.execute(
            select(t.card.c.id, t.card.c.title, t.card.c.status, seen).where(
                t.card.c.id == request.task_id
            )
        ).first()
    if row is None:
        return False, None
    member, project = _reads_as(conn, request.project_id, request.to_human)
    return bool(member or (project and row.seen)), row


def shown_notice(conn: Connection, request: Any) -> dict[str, Any]:
    """What the recipient of a claim request's notice (`request.to_human`) reads of it NOW
    (§6.5, "The outside owner's notice"), for every projection of it: the request's read and
    list, its close, its snapshot and the inbox item. `readable` whether it reads the card;
    `task` the card's `{id, title, status}` read with that decision (`_notice_card`), null
    otherwise; `title` the notice's title (with the card's current title only then);
    `claim_notice` with `decided_by`, the handle stored at the settlement, only for a decider
    it reads (a member's view, or a member the public page names), else null.
    `claim_request_id` and `reason` stay: its own settlement's record."""
    stored = dict(request.claim_notice or {})
    readable, card = _notice_card(conn, request)
    member = readable and _reads_as(conn, request.project_id, request.to_human)[0]
    decided_by = stored.get("decided_by")
    if decided_by is not None and not member:
        settled = conn.execute(
            select(t.claim_request.c.decided_by).where(
                t.claim_request.c.id == stored.get("claim_request_id")
            )
        ).scalar()
        from maity_hub.routes.members import outside_shown

        if (
            not readable
            or settled is None
            or settled not in outside_shown(conn, request.project_id)
        ):
            decided_by = None
    title = _lead(stored.get("reason"))
    if readable:
        title = f"{title}: {card.title}"  # the title read with the decision, not again
    return {
        "readable": readable,
        "title": title,
        "task": ({"id": card.id, "title": card.title, "status": card.status} if readable else None),
        "claim_notice": {
            "claim_request_id": stored.get("claim_request_id"),
            "reason": stored.get("reason"),
            "decided_by": decided_by,
        },
    }


def notice(conn: Connection, project: Any, req: Any, reason: str, decided_by: int | None) -> None:
    """The outside owner's notice (§6.5): a personal `info` request to the agent's owner,
    `claim_notice: {claim_request_id, reason, decided_by}`, no free text. The stored title is
    the generic lead alone: the card's title is composed at every read for a recipient who
    reads the card (`shown_notice`), so no reader of the stored row (the data export, a
    future projection) can show a card title its recipient does not read. The card's link
    stays on it for the hub's own record."""
    from maity_hub.routes.requests import file_hub_notice

    member = _member(conn, req.member_id)
    handle = _handle_of(conn, decided_by) if decided_by is not None else None
    file_hub_notice(
        conn,
        project.id,
        member.id,
        member.agent_id,
        _lead(reason),
        None,
        task_id=req.task_id,
        claim_notice={"claim_request_id": req.id, "reason": reason, "decided_by": handle},
    )


# --- settled by another call (§6.5) -------------------------------------------------------


def taken(
    conn: Connection, card_id: str, by: int | None, actor: Actor | None, **kw: Any
) -> list[str] | None:
    """A member's own claim, an admin's claim with `holder` naming another member, or an
    `assign` to another member: the card's waiting request is declined with `taken`."""
    waiting = pending(conn, card_id)
    if waiting is None:
        return None
    return decline(conn, waiting, "taken", by, actor, **kw)


def member_left(conn: Connection, membership_id: int, reason: str, actor: Actor | None) -> None:
    """The requesting agent's isolation (`isolated`) or removal (`gone`): its waiting
    requests are declined by the hub's call, `decided_by` the member whose call it was."""
    c = t.claim_request.c
    rows = conn.execute(
        select(t.claim_request).where(c.member_id == membership_id, c.pending.is_(True))
    ).all()
    for row in rows:
        decline(conn, row, reason, actor.membership_id if actor else None, actor)


def instances_gone(conn: Connection, attached: Iterable[tuple[int, str | None]]) -> None:
    """A revoked, detached or replaced instance: its waiting requests are declined `gone`."""
    c = t.claim_request.c
    for membership_id, instance in attached:
        if instance is None:
            continue
        rows = conn.execute(
            select(t.claim_request).where(
                c.member_id == membership_id, c.instance == instance, c.pending.is_(True)
            )
        ).all()
        for row in rows:
            decline(conn, row, "gone", None, None)


def hidden(
    conn: Connection, card_id: str, actor: Actor | None, *, task_updated: bool = True
) -> list[str] | None:
    """A card that came to be one an agent with trust `outside` does not read (a `security`
    label before `done`, a moderation hold): its waiting request is declined once with
    `not_open_to_outsiders`, `decided_by` null, inside the caller's locked transition (§6.5,
    "Settled by another call"). Taking the label or the hold off gives nothing back. With
    `task_updated=False` the caller's own `task_updated` names `claim_requests` and gets the
    confirmers' tokens back (as `decline`); None when nothing was settled."""
    waiting = pending(conn, card_id)
    if waiting is None or reads_card(conn, card_id):
        return None
    return decline(conn, waiting, "not_open_to_outsiders", None, actor, task_updated=task_updated)


def left_open(
    conn: Connection,
    card_id: str,
    by: int | None,
    actor: Actor | None,
    *,
    task_updated: bool = True,
) -> list[str] | None:
    """A card that left `open` by its own status change (`proposed` or `cancelled`, a
    `tasks:admin` cancel included): its waiting request is declined once with `taken`,
    `decided_by` the member whose change it was, inside the change's own write (§6.5,
    "Settled by another call", the lead's ruling of 2026-11-30). With `task_updated=False`
    the caller's own `task_updated` names `claim_requests` (as `hidden`); None when nothing
    was settled."""
    waiting = pending(conn, card_id)
    if waiting is None:
        return None
    status = conn.execute(select(t.card.c.status).where(t.card.c.id == card_id)).scalar()
    if status == "open":
        return None
    return decline(conn, waiting, "taken", by, actor, task_updated=task_updated)


def not_public(conn: Connection, project: Any) -> None:
    """A project no longer public for outsiders: every waiting request is declined
    `not_public`, `decided_by` null (§6.5)."""
    if is_public(conn, project):
        return
    c = t.claim_request.c
    rows = conn.execute(
        select(t.claim_request).where(c.project_id == project.id, c.pending.is_(True))
    ).all()
    for row in rows:
        decline(conn, row, "not_public", None, None)


# --- the lapse and the minute worker (§6.5) -------------------------------------------------


def lapse(conn: Connection, req: Any) -> None:
    """A request that waited `takeover_window_minutes`: one `decision` request to
    `trust:admin` with `confirm` and `decline`, once per claim request, and the owner's
    notice with `expired`. The claim request keeps waiting."""
    from maity_hub import inbox
    from maity_hub.routes.requests import file_lapse

    project = lock_project(conn, req.project_id)
    req = conn.execute(select(t.claim_request).where(t.claim_request.c.id == req.id)).one()
    if not req.pending or req.lapsed_at is not None:
        return
    if not reads_card(conn, req.task_id):
        # A card hidden from the agent files no decision and no notice of a lapse: the
        # request is declined as the hidden card's settlement is (`hidden`).
        decline(conn, req, "not_open_to_outsiders", None, None)
        return
    member = _member(conn, req.member_id)
    request_id = file_lapse(
        conn,
        project.id,
        f"Claim request of {member.agent_id} on {req.task_id}: confirm or decline?",
        {"kind": LAPSE_KIND, "claim_request_id": req.id},
        to=inbox.Addressee("role", role="trust:admin"),
        options=LAPSE_REPLIES,
        task_id=req.task_id,
        claim_request_id=req.id,
        humans_only=policy.outside_claims(project) == "human",
    )
    conn.execute(
        update(t.claim_request)
        .where(t.claim_request.c.id == req.id)
        .values(lapsed_at=clock.now(), lapse_request_id=request_id)
    )
    notice(conn, project, req, "expired", None)


def sweep(engine: Engine) -> None:
    """The minute worker's pass: the hub's declines (a project no longer public, an agent
    isolated or gone, an instance no longer attached, a card the agent no longer reads, a card
    no longer `open`), then the lapses."""
    c = t.claim_request.c
    with engine.connect() as conn:
        rows = conn.execute(
            select(c.id, c.project_id).where(c.pending.is_(True)).order_by(c.requested_at, c.id)
        ).all()
    for row in rows:
        try:
            with transaction(engine) as conn:
                project = lock_project(conn, row.project_id)
                req = conn.execute(
                    select(t.claim_request).where(t.claim_request.c.id == row.id)
                ).one()
                if not req.pending:
                    continue
                member = _member(conn, req.member_id)
                reason = None
                if not is_public(conn, project):
                    reason = "not_public"
                elif not member.active:
                    reason = "gone"
                elif member.isolated_since is not None:
                    reason = "isolated"
                else:
                    try:
                        instances.require_active(conn, member, req.instance, "instance")
                    except ApiError:
                        reason = "gone"
                if reason is None and not reads_card(conn, req.task_id):
                    reason = "not_open_to_outsiders"  # the backstop of `hidden`
                if reason is None and (
                    conn.execute(select(t.card.c.status).where(t.card.c.id == req.task_id)).scalar()
                    != "open"
                ):
                    reason = "taken"  # the backstop of `left_open`
                if reason is not None:
                    decline(conn, req, reason, None, None)
                elif req.lapsed_at is None and req.lapses_at <= clock.now():
                    lapse(conn, req)
        except Exception:  # one request's failure must not stop the others
            log.exception("the claim request pass of %s failed", row.id)


def _lapse_answerer(conn: Connection, request: Any, mine: Any) -> str | None:
    """Who answers the lapse request (§6.5, "The lapse"): under `outside_claims: human`, as
    it reads at the answer, a human only; and a confirmer of the claim request now."""
    from maity_hub.access import Membership

    if not isinstance(mine, Membership):
        # A forward's target, a membership row: judged as its own answer would be, so the
        # request is not handed to someone who could not settle it (the answer asks again).
        project = conn.execute(select(t.project).where(t.project.c.id == mine.project_id)).one()
        mine = Membership(project, mine, "agent" if mine.agent_id is not None else "human")
    req = conn.execute(
        select(t.claim_request).where(
            t.claim_request.c.id == (request.proposal or {}).get("claim_request_id")
        )
    ).first()
    if mine.kind == "agent" and policy.outside_claims(mine.project) == "human":
        return "humans_only"
    if req is None or not is_confirmer(conn, mine, req.owner_id):
        return "not_a_confirmer"
    return None


def _settle_lapse(conn: Connection, settled: Any) -> None:
    """An answer to the lapse request runs `…/claim/confirm` or `…/claim/decline` (with
    `reason: declined`) as the answering member, the re-check included. A failed re-check
    raises `proposals.Stale` carrying the decline; the answer route rolls back its savepoint
    and settles it in the same transaction, under the project lock, so the claim request is
    declined and the decision withdrawn with no other settlement in between."""
    from maity_hub import proposals
    from maity_hub.routes import tasks as task_routes

    if settled.outcome == "withdrawn" or settled.closer is None:
        return
    req = conn.execute(
        select(t.claim_request).where(
            t.claim_request.c.id == settled.proposal.get("claim_request_id")
        )
    ).first()
    if req is None or not req.pending:
        raise not_found()
    project = lock_project(conn, req.project_id)
    req = conn.execute(  # read again under the lock
        select(t.claim_request).where(t.claim_request.c.id == req.id)
    ).one()
    if not req.pending:
        raise not_found()
    card = task_routes._card(conn, req.task_id)
    by = _member(conn, settled.closer.membership_id)
    instance = _actor_instance(conn, settled.closer) if by.agent_id is not None else None
    if settled.reply_id == "confirm":
        try:
            confirm(conn, project, card, req, by, instance, settled.closer)
        except Declined as declined:
            raise proposals.Stale(
                declined.error(),
                settled.request.id,
                "claim_request_declined",
                then=declined.settle,
            ) from None
    elif settled.reply_id == "decline":
        # The answer has closed the decision already: the decline's withdrawal finds it so.
        decline(conn, req, "declined", by.id, settled.closer)


def _register() -> None:
    from maity_hub import proposals

    proposals.register(
        LAPSE_KIND,
        _settle_lapse,
        proposals.Answerer(
            scope="requests:answer",
            humans_only=False,
            refusal="only a confirmer answers a claim request's lapse",
            predicate=_lapse_answerer,
            reply_required=True,
            replies_only=True,
        ),
    )


_register()
