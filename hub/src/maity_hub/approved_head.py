"""The approved head of a card and of a pull request (docs/api.md §2.3 "Approved head", §6.1
`head_approvals`, §11.7): a head is approved when at least `policy.head_approvals` members
each give an approval of exactly that head.

The count is judged as the card, its review results and its members stand at the call and
stored nowhere, as own approvals are. It reads the review results through own approvals' one
reading (`own_approvals.latest_approves`: each member's latest result, the signer record, the
current membership, the pull request's tie to the card) and differs only in who is left out
(`approvals`). The answer of the read is `answer`, a function of what was read and nothing
else.

Built here: the count and the read. The refusal of a move to `done`, the override and
`merged_closes` under the field (§6.4, §6.6) are not: only review results are counted, never
a human's own move or signature, which §11.7 leaves out of the read.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, select

from maity_hub import cards, own_approvals, policy, reviews
from maity_hub import tables as t

STATES = ("open", "merged", "closed")


@dataclass(frozen=True)
class Approval:
    """One member's approval of a head by a review result (§11.7 `approvals`)."""

    by: str
    kind: str
    head: str
    seq: int

    def shown(self) -> dict[str, Any]:
        return {"by": self.by, "kind": self.kind, "head": self.head, "seq": self.seq}


def _left_out(conn: Connection, card: Any) -> set[str]:
    """The members that hold the card or filed its current report, agent or human (§2.3, "Who
    is left out"): nobody approves a head of a card they hold or reported themselves."""
    members: set[str] = set()
    if card.claim_holder is not None:
        held = conn.execute(
            select(t.membership.c.agent_id, t.membership.c.human_id).where(
                t.membership.c.id == card.claim_holder
            )
        ).first()
        if held is not None:
            holder = held.agent_id if held.agent_id is not None else held.human_id
            if holder is not None:
                members.add(str(holder))
    reporter = (card.report or {}).get("reported_by")
    if isinstance(reporter, str) and reporter:
        members.add(reporter)
    return members


def approvals(conn: Connection, card: Any, project: Any) -> list[Approval]:
    """The approvals that count for the card now, one per member, oldest first (§2.3).

    Each is a member's latest review result for the card, an `approve` that may count
    (`own_approvals.latest_approves`), on whatever head it names. Its author stands now: an
    agent `policy.own_agents` counts as the project's own and no outside agent, a human of the
    project. Left out are the members that hold the card or filed its current report, and on
    outsiders' work also everyone own approvals leave out: the owners of the agents that hold
    or reported it, and those owners' agents. On a card of the project's own members the other
    agents of the same owner count, and so does that owner."""
    left_out = _left_out(conn, card)
    owners: set[str] = set()
    if own_approvals.outsiders_work(conn, card, project):
        owners = own_approvals._excluded_owners(conn, card)
    found: list[Approval] = []
    for member, (kind, head, seq) in own_approvals.latest_approves(conn, card, project).items():
        if member in left_out:
            continue
        # A head is 40 hex (§2.3). The API stores no other (`reviews.check`); a stored row
        # that names one approves nothing here, so no answer names a head that is none. Own
        # approvals keep their own comparison with the reported head, unchanged.
        if reviews.HEAD.fullmatch(head) is None:
            continue
        if kind == "agent":
            if not own_approvals._own_agent(conn, project, member, owners):
                continue
        elif member in owners or not own_approvals._human_of_the_project(conn, project, member):
            continue
        found.append(Approval(member, kind, head, seq))
    return sorted(found, key=lambda approval: approval.seq)


def observed(conn: Connection, project_id: str, number: int) -> dict[str, str] | None:
    """`{state, head_sha}` from the hub's stored read of the pull request (§11.7), None when
    the hub holds no read of it or its read says the forge does not have it. A read whose
    state is none of the three or whose head is no full commit id is no read of a head."""
    data = cards.pr_observation(conn, project_id, number)
    state, head = data.get("state"), data.get("head_sha")
    if data.get("found") is not True or state not in STATES:
        return None
    if not isinstance(head, str) or not reviews.HEAD.fullmatch(head):
        return None
    return {"state": state, "head_sha": head}


def naming(conn: Connection, project_id: str, number: int) -> list[Any]:
    """The cards whose current report names the pull request (`report.pr.number` with
    `pr_status: found`), a `cancelled` card left out (§11.7 `card`)."""
    return [
        card
        for card in cards.naming_pr(conn, project_id, number, t.card.c.status != "cancelled")
        if (card.report or {}).get("pr_status") == "found"
    ]


def _report_head(stored: Any) -> str | None:
    """`report_head` as the read answers it: the stored `report.head` when it is 7 to 64
    lowercase hex, else None. A report is checked where it is written and its row is served
    as stored; a row from before a check, or one made by hand, may hold another form, and the
    cli's merge command takes the answer whole or not at all (`maity.approvedhead`), so one
    odd stored head would cost it the approved head. Nobody merges on this value."""
    # The hub's one pattern of that form, the checkpoint's. Imported here, as the other
    # modules below the routes import a route's names: the routes import those modules.
    from maity_hub.routes.tasks import SHA

    return stored if isinstance(stored, str) and SHA.fullmatch(stored) else None


def answer(
    number: int,
    needed: int,
    named: list[tuple[str, Any]],
    seen: dict[str, str] | None,
    counting: list[Approval],
) -> dict[str, Any]:
    """The body of §11.7 from what was read: the pull request's number, `policy.
    head_approvals`, the cards naming it as `(id, report.head)` with the head as stored, the
    stored read and the one card's approvals. Nothing is read here."""
    card, stored = named[0] if len(named) == 1 else (None, None)
    body: dict[str, Any] = {
        "pr": number,
        "card": card,
        "report_head": _report_head(stored),
        "observed": seen,
        "needed": needed,
        "counted": 0,
        "approved_head": None,
        "approvals": [],
        "reason": None,
    }
    if needed == 0:
        return {**body, "reason": "off"}
    if not named:
        return {**body, "reason": "no_card"}
    if len(named) > 1:
        return {**body, "reason": "several_cards"}
    body["approvals"] = [approval.shown() for approval in counting]
    if seen is None:
        # Listed as they count, and no approved head: nothing is merged on what the hub has
        # not seen.
        return {**body, "reason": "not_observed"}
    by_head: dict[str, list[Approval]] = {}
    for approval in counting:
        by_head.setdefault(approval.head, []).append(approval)
    approved = [head for head, given in by_head.items() if len(given) >= needed]
    current = seen["head_sha"]
    if not approved:
        return {**body, "counted": len(by_head.get(current, [])), "reason": "not_approved"}
    # Of several the observed one, else the one whose latest counted approval is the newest.
    head = (
        current
        if current in approved
        else max(approved, key=lambda one: max(a.seq for a in by_head[one]))
    )
    return {**body, "counted": len(by_head[head]), "approved_head": head}


def of_pull_request(conn: Connection, project: Any, number: int) -> dict[str, Any]:
    """§11.7 for one pull request of the project: from the cards, the review results and the
    stored read as they stand, asking the forge nothing and writing nothing."""
    needed = policy.head_approvals(project)
    named = naming(conn, project.id, number)
    counting: list[Approval] = []
    if needed and len(named) == 1:
        counting = approvals(conn, named[0], project)
    return answer(
        number,
        needed,
        [(card.id, (card.report or {}).get("head")) for card in named],
        observed(conn, project.id, number),
        counting,
    )
