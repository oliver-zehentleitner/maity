"""The rules of cards: statuses, transitions, done authority, edges, routing (docs/api.md §6.4).

Pure functions and small queries; the routes in `routes/tasks.py` apply them
inside one transaction.
"""

from __future__ import annotations

from collections.abc import Collection
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    ColumnElement,
    Connection,
    Select,
    and_,
    delete,
    insert,
    or_,
    select,
    true,
    update,
)

from maity_hub import clock
from maity_hub import tables as t
from maity_hub.errors import ApiError, forbidden, invalid
from maity_hub.scopes import ROLES, has_scope, role_tokens

if TYPE_CHECKING:  # access imports the caller, which reads the claims below: cards stays a leaf
    from maity_hub.access import Membership

KINDS = ("task", "maintenance_round", "release", "contract", "setup")
LABELS = ("fix", "feature", "chore")
# The built-in roles a card may be for (§6.4), besides a project's own (§2.3): every role
# that does a card's work, which the proxy, the manager and the expert do not; never the
# steward, which asks the owners of the work and is no one's work queue (§2.3 "The steward").
NEEDS = tuple(role for role in ROLES if role not in ("proxy", "manager", "expert", "steward"))
STATUSES = ("proposed", "open", "in_progress", "blocked", "review", "done", "cancelled")
# The one list of closed statuses. A closed card keeps its holder's columns as a record, so
# every reader of claims leaves these out; `open_claims` does it for them.
CLOSED = ("done", "cancelled")
CREATE_STATUSES = ("proposed", "open")
# The two signatures under `done_authority: reviewer_and_tester` and their scopes (§6.4).
SIGNATURES = {"review": "tasks:review", "test": "tasks:test"}
# Who moves a reported card to done under each `done_authority` (§6.4), by built-in role:
# the one table every reader derives its own shape from. `holder` is not in it (the holding
# instance, `holds`), and `admin` names no role: each reader keeps its own admin check.
DONE_AUTHORITY: dict[str, tuple[str, ...]] = {
    "reviewer": ("reviewer",),
    "tester": ("tester",),
    "reviewer_and_tester": ("reviewer", "tester"),
    "admin": (),
}
# The scope each role of the table holds the authority by.
DONE_ROLE_SCOPES = {"reviewer": "tasks:review", "tester": "tasks:test"}


class _Instances:
    """How `open_claims` picks by instance, besides one named instance or None."""

    def __init__(self, name: str) -> None:
        self.name = name

    def __repr__(self) -> str:
        return self.name


EITHER = _Instances("EITHER")  # with an instance or without one
SOME_INSTANCE = _Instances("SOME_INSTANCE")  # an instance's, none a bridge holds


def open_claims(
    holder: int | Collection[int] | ColumnElement[Any] | None,
    *,
    instance: str | None | _Instances = EITHER,
    status: str | Collection[str] | None = None,
) -> ColumnElement[bool]:
    """The cards held and not closed (§6.5), as a condition on `card`. A closed card keeps its
    holder's columns, so a reader without the status test counts them as held (#1304, #1305).

    `holder`: a membership id, several, a column to compare with, or None for any holder.
    `instance`: one instance's claims, None for those a bridge holds (no instance),
    `SOME_INSTANCE` for any instance's, `EITHER` (the default) for all.
    `status`: only these of the open statuses."""
    c = t.card.c
    where: list[ColumnElement[bool]] = [c.status.not_in(CLOSED)]
    if holder is None:
        where.append(c.claim_holder.is_not(None))
    elif isinstance(holder, int | ColumnElement):
        where.append(c.claim_holder == holder)
    else:
        where.append(c.claim_holder.in_(list(holder)))
    if instance is SOME_INSTANCE:
        where.append(c.claim_instance.is_not(None))
    elif instance is None:
        where.append(c.claim_instance.is_(None))
    elif isinstance(instance, str):
        where.append(c.claim_instance == instance)
    if isinstance(status, str):
        where.append(c.status == status)
    elif status is not None:
        where.append(c.status.in_(list(status)))
    return and_(*where)


def invalid_transition(current: str, wanted: str) -> ApiError:
    return ApiError(
        409,
        "invalid_transition",
        f"a card cannot go from {current} to {wanted} this way",
        {"from": current, "to": wanted},
    )


def holds(mine: Membership, card: Any) -> bool:
    """The holder is the holding instance (§6.4): a sibling of the team does not hold,
    and an agent's claim that names no instance is held by nobody (fails closed)."""
    if card.claim_holder != mine.id:
        return False
    if mine.kind != "agent":
        return True
    if mine.bridged:  # through a bridge the agent holds without an instance (§2.3)
        return card.claim_instance is None
    return mine.instance is not None and card.claim_instance == mine.instance


def sibling_holds(mine: Membership, card: Any) -> bool:
    """Another instance of the caller's own team holds the card."""
    return card.claim_holder == mine.id and not holds(mine, card)


def has_done_authority(conn: Connection, mine: Membership, card: Any) -> bool:
    """Who moves a card to done, by `policy.done_authority` (§6.1); under
    `reviewer_and_tester` who may sign it (`sign`). A role that reviews or tests gives an
    outside agent none (`outside_caller`); the holder's is the holder's (§2.3)."""
    authority = mine.project.done_authority
    if authority == "holder":
        return holds(mine, card)
    if not done_roles(authority):  # `admin`, and a value the table does not know
        return mine.may("tasks:admin")
    if outside_caller(conn, mine):
        return False
    return any(mine.may(scope) for scope in done_scopes(authority))


def done_roles(authority: str) -> tuple[str, ...]:
    """The built-in roles that hold `authority` (§6.4): none for `holder` and `admin`."""
    return DONE_AUTHORITY.get(authority, ())


def done_scopes(authority: str) -> tuple[str, ...]:
    """The scopes that hold `authority`, any one of them (§6.4): `tasks:admin` under
    `admin`, none under `holder`."""
    if authority == "admin":
        return ("tasks:admin",)
    return tuple(DONE_ROLE_SCOPES[role] for role in done_roles(authority))


def done_role_tokens(authority: str) -> list[str]:
    """The `role:` tokens an event names to reach the roles that hold `authority`, the
    security teams built on them included (`scopes.role_tokens`)."""
    return [token for role in done_roles(authority) for token in role_tokens(role)]


def outside_caller(conn: Connection, mine: Membership) -> bool:
    """The caller is an agent `own_approvals.outside_agent` counts as outside (§2.3; that
    function is the one definition). Whatever its role, it
    holds no done authority through `tasks:review` or `tasks:test` and signs no approval
    (§2.3 "Own approvals", §6.2)."""
    if mine.kind != "agent":
        return False
    from maity_hub import own_approvals  # own_approvals reads cards

    return own_approvals.outside_agent(conn, mine.project, mine.principal_id)


def two_signatures(project: Any) -> bool:
    return bool(project.done_authority == "reviewer_and_tester")


def sign(
    conn: Connection, mine: Membership, card: Any, approve: str | None, revision: int | None
) -> dict[str, Any]:
    """The card's `approvals` with the caller's signature on `revision` (§6.4): the one its
    scope gives, or under both the one it names. One member never fills both; a place
    already filled keeps its signature while its signer still stands (`standing`)."""
    slot = approve or _only_slot(mine)
    # An outside agent signs nothing, as for a missing scope (§2.3 "Own approvals").
    if not mine.may(SIGNATURES[slot]) or outside_caller(conn, mine):
        raise forbidden(SIGNATURES[slot], "this signature needs another scope")
    current = standing(conn, mine.project.id, card.approvals)
    other = current["test" if slot == "review" else "review"]
    if other is not None and other["by"] == mine.principal_id:
        raise invalid({"approve": "same_member"})
    if current[slot] is not None:
        return dict(current)
    mark = {"by": mine.principal_id, "at": clock.rfc3339(clock.now()), "revision": revision}
    return {**current, slot: mark}


def _stands(conn: Connection, project_id: str, signer: str, scope: str) -> bool:
    """Whether `signer` is still an active member of the project, not isolated, whose
    trust and role give `scope` (§6.4), and, for an agent, not one `own_approvals.outside_agent`
    counts as outside now: the same eligibility as a new signature (`sign`), checked again
    wherever a stored signature is read (§2.3 "Own approvals")."""
    m = t.membership.c
    row = conn.execute(
        select(m.trust, m.role_base, m.human_id, m.isolated_since).where(
            m.project_id == project_id,
            (m.human_id == signer) | (m.agent_id == signer),
            m.active.is_(True),
        )
    ).first()
    if row is None or row.isolated_since is not None:
        return False
    kind = "human" if row.human_id is not None else "agent"
    if not has_scope(row.trust, row.role_base, kind, scope):
        return False
    if kind == "agent":
        from maity_hub import own_approvals  # own_approvals reads cards

        # `outside_agent` reads only the project's id.
        return not own_approvals.outside_agent(conn, SimpleNamespace(id=project_id), signer)
    return True


def standing(conn: Connection, project_id: str, approvals: Any) -> dict[str, Any]:
    """`approvals` with only the signatures whose signer still stands (`_stands`): a
    signature counts while the member who gave it may give it, not after a demotion, a
    removal or an isolation (§6.4)."""
    current = dict(approvals or {"review": None, "test": None})
    for slot, scope in SIGNATURES.items():
        mark = current.get(slot)
        if mark is not None and not _stands(conn, project_id, mark["by"], scope):
            current[slot] = None
    return current


def drop_signatures(conn: Connection, project_id: str, signer: str | None, actor: Any) -> None:
    """Clears the signatures `signer` gave on the project's cards in review that it no
    longer stands for (§6.4), after its trust, role or role base went down, its removal or
    its isolation, so a later return does not bring them back; with `signer` None, every
    signer's (a role's base changed for all its members). Every path that lowers a
    member's standing calls it. Each card emits `task_updated` with
    `fields: ["approvals"]`."""
    from maity_hub.card_events import emit_task_updated  # card_events reads cards

    rows = conn.execute(
        select(t.card).where(
            t.card.c.project_id == project_id,
            t.card.c.status == "review",
            t.card.c.approvals.is_not(None),
        )
    ).all()
    state = None
    for card in rows:
        approvals = card.approvals or {}
        if signer is not None and not any(
            (approvals.get(s) or {}).get("by") == signer for s in SIGNATURES
        ):
            continue
        kept = standing(conn, project_id, approvals)
        if kept == approvals:
            continue
        conn.execute(update(t.card).where(t.card.c.id == card.id).values(approvals=kept))
        if state is None:
            state = conn.execute(
                select(t.project.c.state).where(t.project.c.id == project_id)
            ).scalar_one()
        emit_task_updated(
            conn,
            project_id,
            card,
            {
                "id": card.id,
                "fields": ["approvals"],
                "approvals": kept,
                "history": [],
                "project_state": state,
            },
            actor=actor,
        )


def new_signature(before: dict[str, Any] | None, after: dict[str, Any]) -> dict[str, Any] | None:
    """The place a call filled and the revision it signed, for the event: the card's view
    shows no signatures once it closes, and a rework clears them, so the view cannot tell."""
    was = before or {}
    for slot in SIGNATURES:
        mark = after.get(slot)
        if mark is not None and was.get(slot) is None:
            return {"slot": slot, "revision": mark["revision"]}
    return None


def _only_slot(mine: Membership) -> str:
    held = [slot for slot, scope in SIGNATURES.items() if mine.may(scope)]
    if len(held) != 1:
        raise invalid({"approve": "required"})
    return held[0]


def signed_by_two(approvals: dict[str, Any], revision: int | None) -> bool:
    """Both signatures, on the revision the card's report is at (§6.4)."""
    marks = (approvals.get("review"), approvals.get("test"))
    return all(m is not None and m["revision"] == revision for m in marks)


def check_transition(conn: Connection, mine: Membership, card: Any, wanted: str) -> None:
    """A `PATCH {status}`: the transition table of §6.4."""
    current = card.status
    if wanted == current:
        return
    if wanted == "cancelled" and current not in CLOSED:
        if mine.may("tasks:admin") or (current == "open" and card.created_by == mine.id):
            return
        raise ApiError(
            403, "forbidden", "cancelling this card needs tasks:admin", {"scope": "tasks:admin"}
        )
    simple = {("proposed", "open"), ("open", "proposed")}
    if (current, wanted) in simple:
        return
    if (current, wanted) == ("blocked", "done") and merged_in_review(mine.project, card):
        # A merged report waits behind a request: the merge is what review asked for (§6.6).
        current = "review"
    if (current, wanted) in {("review", "done"), ("review", "in_progress")}:
        if has_done_authority(conn, mine, card):
            refuse_same_team_review(mine, card)
            return
        raise ApiError(
            403, "forbidden", "this needs done authority", {"scope": authority_scope(mine)}
        )
    if (current, wanted) == ("in_progress", "done") and mine.project.done_authority == "holder":
        if holds(mine, card):
            return
        raise ApiError(409, "not_holder", "only the holder moves this card to done")
    raise invalid_transition(current, wanted)


def merged_in_review(project: Any, card: Any) -> bool:
    """`blocked` from `review` with the report's pull request observed merged, under a
    policy that closes with one move (two signatures stay a `review→done`, §6.4)."""
    from maity_hub import merged  # merged reads cards

    return (
        card.status_before_block == "review"
        and merged.merged(card.report)
        and not two_signatures(project)
    )


def pr_number(card: Any) -> Any:
    """The number of the pull request the card's current report names (§6.6), None without
    one."""
    return ((card.report or {}).get("pr") or {}).get("number")


# Below this a JSON number equal to an integer reads back on every engine as its digits, or
# for a float as its digits and a fraction (`5.0`; SQLite writes a REAL in exponent form only
# from 1e15 on, past 2**63 for an integer). From it on, `may_name_pr` narrows nothing.
NARROWED_BELOW = 10**15


def may_name_pr(number: int) -> ColumnElement[bool]:
    """A condition in SQL that every card whose current report names the pull request
    `number` meets, and most others do not: `report.pr.number` as text is `number`'s digits,
    or those digits and a fraction (and for 1 also `true`, which Python counts as 1). It only
    narrows the read; the match is `pr_number`'s, in Python, for the reason `naming_pr` gives
    (a text form also matches the string "5")."""
    if number >= NARROWED_BELOW:
        return true()
    shown = t.card.c.report[("pr", "number")].as_string()
    forms = [shown == str(number), shown.like(f"{number}.%")]
    if number == 1:
        forms.append(shown == "true")
    return or_(*forms)


def naming_pr(
    conn: Connection, project_id: str, number: int, *where: ColumnElement[bool]
) -> list[Any]:
    """The cards of the project whose current report names the pull request `number`, any
    status, among those `where` lets through (decided in the statement that reads them, as
    `public_cards.outside_clause` requires). The read is narrowed in SQL (`may_name_pr`);
    the report is JSON on the card and is compared in Python: `pr.number` is only bounded
    below (`PullRequestIn`), so a cast to an integer column in SQL could fail on PostgreSQL
    for one stored number and refuse every lookup of the project, and a text comparison
    alone also matches a string."""
    rows = conn.execute(
        select(t.card).where(
            t.card.c.project_id == project_id,
            t.card.c.report.is_not(None),
            may_name_pr(number),
            *where,
        )
    )
    return [row for row in rows if pr_number(row) == number]


def pr_observation(conn: Connection, project_id: str, number: int) -> dict[str, Any]:
    """The probe's stored read of the project's pull request `number`, `{}` when there is
    none."""
    data = conn.execute(
        select(t.forge_observation.c.data).where(
            t.forge_observation.c.project_id == project_id,
            t.forge_observation.c.kind == "pr",
            t.forge_observation.c.ref == str(number),
        )
    ).scalar()
    return dict(data or {})


def pr_names_card(conn: Connection, card: Any, number: int) -> bool:
    """Whether the forge shows the pull request `number` as the card's own: the probe's
    stored read of it names the card in its title or body (`forge.card_ids`), the tie a merge
    needs before it closes a card (`merged._not_its_own`, §6.6). No stored read, or one from
    before the hub kept the card ids, names no card."""
    named = pr_observation(conn, card.project_id, number).get("card_ids")
    return isinstance(named, list) and card.id.lower() in named


def refuse_same_team_review(mine: Membership, card: Any) -> None:
    """Under `review_within_team: false` one instance does not judge another's work:
    the reporting team's other instances do not move it out of review (§6.18)."""
    if mine.instance is None or mine.row.review_within_team:
        return
    reporters = card.reported_instances or []
    # Any other instance of the caller's team that ever reported the card (§6.18).
    others = [
        r["instance"]
        for r in reporters
        if r.get("member_id") == mine.principal_id
        and r.get("instance") not in (None, mine.instance)
    ]
    if not others:
        return
    raise ApiError(
        403,
        "forbidden",
        "another instance of your team reported this card; it is not yours to review",
        {"reason": "same_team_review", "instance": others[-1]},
    )


def authority_scope(mine: Membership) -> str:
    """The one scope a refusal for lack of done authority names: the first that holds it
    (`tasks:review` under `reviewer_and_tester`), else `tasks:write`."""
    return next(iter(done_scopes(mine.project.done_authority)), "tasks:write")


def _dependency_select(card_id: str, *columns: Any) -> Select[Any]:
    """The one join to the cards `card_id` depends on, reading only `columns`."""
    return (
        select(*columns)
        .join(t.card_edge, t.card_edge.c.to_card == t.card.c.id)
        .where(t.card_edge.c.from_card == card_id, t.card_edge.c.kind == "depends_on")
    )


def dependencies(conn: Connection, card_id: str) -> list[Any]:
    """The cards this card depends on, whole rows ordered by id."""
    return list(conn.execute(_dependency_select(card_id, t.card).order_by(t.card.c.id)).all())


def open_dependencies(conn: Connection, card_id: str) -> list[str]:
    """The ids of the open cards this card depends on, sorted. It runs on every close and
    merge, so it reads only the id and the status, not a card's text or report."""
    rows = conn.execute(_dependency_select(card_id, t.card.c.id, t.card.c.status)).all()
    return sorted(row.id for row in rows if row.status not in CLOSED)


def refuse_open_dependencies(conn: Connection, card_id: str, reader: Membership) -> None:
    children = list(
        conn.execute(
            select(t.card.c.id).where(t.card.c.parent == card_id, t.card.c.status.not_in(CLOSED))
        ).scalars()
    )
    pending = sorted(set(open_dependencies(conn, card_id)) | set(children))
    if pending:
        from maity_hub import access, public_cards

        if access.reads_from_outside(reader):
            visible = set(
                conn.scalars(
                    select(t.card.c.id).where(
                        t.card.c.id.in_(pending), public_cards.outside_clause()
                    )
                )
            )
            pending = [item for item in pending if item in visible]
            children = [item for item in children if item in visible]
        raise ApiError(
            409,
            "dependencies_open",
            "dependencies or children are not done",
            {"open": pending, **({"children": sorted(children)} if children else {})},
        )


def check_edge_targets(conn: Connection, project_id: str, field: str, ids: list[str]) -> None:
    if not ids:
        return
    found = set(
        conn.execute(
            select(t.card.c.id).where(t.card.c.project_id == project_id, t.card.c.id.in_(ids))
        ).scalars()
    )
    if found != set(ids):
        raise invalid({field: "unknown_task"}, "an edge names a card that is not in this project")


def check_subtask_graph(
    conn: Connection,
    project_id: str,
    card_id: str,
    *,
    kind: str,
    parent: str | None,
    depends_on: list[str] | None,
    fields: set[str],
) -> None:
    """Validate the resulting graph under the project lock, before either edge write.

    In particular, removing a parent and adding a dependency in one PATCH must not
    be checked against the old parent gate.
    """
    rows = {
        row.id: row for row in conn.execute(select(t.card).where(t.card.c.project_id == project_id))
    }
    old_parent = rows[card_id].parent if card_id in rows else None
    if parent is not None:
        if parent == card_id:
            raise invalid({"parent": "self"})
        if parent not in rows:
            raise invalid({"parent": "unknown_task"})
        target = rows[parent]
        if kind == "release" or target.kind == "release":
            raise invalid({"parent": "release_card"})
        if target.parent is not None:
            raise invalid({"parent": "too_deep"})
        if any(row.parent == card_id for row in rows.values()):
            raise invalid({"parent": "has_children"})
        if parent != old_parent and target.status in CLOSED:
            raise invalid({"parent": "parent_closed"})
    graph: dict[str, set[str]] = {key: set() for key in [*rows, card_id]}
    for edge in conn.execute(
        select(t.card_edge.c.from_card, t.card_edge.c.to_card).where(
            t.card_edge.c.from_card.in_(rows), t.card_edge.c.kind == "depends_on"
        )
    ):
        graph[edge.from_card].add(edge.to_card)
    if depends_on is not None:
        if card_id in depends_on:
            raise invalid({"depends_on": "self"})
        check_edge_targets(conn, project_id, "depends_on", depends_on)
        graph[card_id] = set(depends_on)
    for row in rows.values():
        gate = parent if row.id == card_id else row.parent
        if gate is not None:
            graph[gate].add(row.id)
    if card_id not in rows and parent is not None:
        graph[parent].add(card_id)
    seen: set[str] = set()
    frontier = list(graph[card_id])
    while frontier:
        current = frontier.pop()
        if current == card_id:
            raise invalid({field: "cycle" for field in sorted(fields)})
        if current not in seen:
            seen.add(current)
            frontier.extend(graph[current])


def _edges(conn: Connection, card_id: str, kind: str) -> set[str]:
    return set(
        conn.execute(
            select(t.card_edge.c.to_card).where(
                t.card_edge.c.from_card == card_id, t.card_edge.c.kind == kind
            )
        ).scalars()
    )


def set_depends_on(conn: Connection, card_id: str, ids: list[str]) -> bool:
    """Replace the card's dependencies; True when they changed.

    A plain write: the caller has run `check_subtask_graph` with the same `depends_on`
    under the same project lock. That check refuses a self edge, an unknown card and a
    cycle over the resulting graph, parent gates included.
    """
    ids = list(dict.fromkeys(ids))
    if set(ids) == _edges(conn, card_id, "depends_on"):
        return False
    conn.execute(
        delete(t.card_edge).where(
            t.card_edge.c.from_card == card_id, t.card_edge.c.kind == "depends_on"
        )
    )
    for target in ids:
        conn.execute(
            insert(t.card_edge).values(from_card=card_id, to_card=target, kind="depends_on")
        )
    return True


def set_symmetric(
    conn: Connection, project_id: str, card_id: str, ids: list[str], field: str
) -> set[str]:
    """Replace a symmetric edge, `ships_with` or `related`: the hub mirrors every edge on
    the other card (§6.4). `ships_with` never names a release card; `related` permits
    release cards and gates nothing.

    Returns the other cards whose edges of this kind changed with it.
    """
    ids = list(dict.fromkeys(ids))
    before = _edges(conn, card_id, field)
    if set(ids) == before:
        return set()
    if card_id in ids:
        raise invalid({field: "self"})
    check_edge_targets(conn, project_id, field, ids)
    if (
        field == "ships_with"
        and ids
        and conn.execute(
            select(t.card.c.id).where(t.card.c.id.in_([card_id, *ids]), t.card.c.kind == "release")
        ).first()
    ):
        # A release ships cards; it is never one of the cards shipped together (§6.7).
        raise invalid({"ships_with": "release_card"}, "ships_with never names a release card")
    both = (t.card_edge.c.from_card == card_id) | (t.card_edge.c.to_card == card_id)
    conn.execute(delete(t.card_edge).where(both, t.card_edge.c.kind == field))
    for other in ids:
        for a, b in ((card_id, other), (other, card_id)):
            conn.execute(insert(t.card_edge).values(from_card=a, to_card=b, kind=field))
    return before ^ set(ids)


def area_owner(conn: Connection, project_id: str, area: str | None) -> int | None:
    """The membership owning the narrowest area that contains `area` (§6.2 routing); a
    guest, an expert or a steward is never routed to (§2.3, "The steward")."""
    if not area:
        return None
    rows = conn.execute(
        select(t.membership.c.id, t.membership.c.areas, t.membership.c.joined_at)
        .where(
            t.membership.c.project_id == project_id,
            t.membership.c.active.is_(True),
            t.membership.c.trust != "guest",
            t.membership.c.role.not_in(("expert", "steward")),
        )
        .order_by(t.membership.c.joined_at, t.membership.c.id)
    ).all()
    best: tuple[int, int] | None = None  # (length of the owning area, membership id)
    for row in rows:
        for owned in row.areas:
            if _contains(owned, area) and (best is None or len(owned) > best[0]):
                best = (len(owned), row.id)
    return best[1] if best else None


def routed_owner(conn: Connection, project_id: str, area: str | None) -> int | None:
    """Whom area routing assigns a new card (§6.2): the narrowest area's owner when that
    owner is an agent, else nobody. A human owner leaves the card unassigned and routing
    does not go on to a wider area; it stays the card's `area_owner` for the audience."""
    owner = area_owner(conn, project_id, area)
    if owner is None:
        return None
    agent = conn.execute(
        select(t.membership.c.agent_id).where(t.membership.c.id == owner)
    ).scalar_one()
    return owner if agent is not None else None


def _contains(owned: str, area: str) -> bool:
    if owned == "/":
        return True
    owned_dir = owned if owned.endswith("/") else owned + "/"
    return area == owned or area.startswith(owned_dir) or area + "/" == owned_dir


def edges(conn: Connection, card_id: str) -> dict[str, list[str]]:
    """A card's `depends_on`, `ships_with` and `related`, sorted as the card view shows them."""
    found: dict[str, list[str]] = {"depends_on": [], "ships_with": [], "related": []}
    for to_card, kind in conn.execute(
        select(t.card_edge.c.to_card, t.card_edge.c.kind).where(t.card_edge.c.from_card == card_id)
    ):
        found.setdefault(kind, []).append(to_card)
    return {kind: sorted(ids) for kind, ids in found.items()}
