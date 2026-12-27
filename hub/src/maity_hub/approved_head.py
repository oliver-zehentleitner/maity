"""The approved head of a card and of a pull request (docs/api.md §2.3 "Approved head", §6.1
`head_approvals`, §11.7): a head is approved when at least `policy.head_approvals` members
each give an approval of exactly that head.

The count is judged as the card, its review results and its members stand at the call and
stored nowhere, as own approvals are. It reads the review results through own approvals' one
reading (`own_approvals.latest_approves`: each member's latest result, the signer record, the
current membership, the pull request's tie to the card) and differs only in who is left out
(`approvals`). The answer of the read is `answer`, a function of what was read and nothing
else.

The read counts review results only, never a human's own move or signature, which §11.7
leaves out. The gate in front of a move to `done` (`unapproved`, §6.4) counts on the same
approvals (`approvals`) and adds those two: it is asked by every `PATCH` that moves a card to
`done`, by a report with `done` and by the hub's own close after a merge (§6.6), under the
project's lock, and answers nothing while `policy.head_approvals` is 0.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, select

from maity_hub import cards, jcs, own_approvals, policy, reviews
from maity_hub import tables as t
from maity_hub.errors import ApiError, invalid

REASON = "head_approvals"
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


def _excluded(conn: Connection, card: Any, project: Any) -> tuple[set[str], set[str]]:
    """Who gives no approval of a head of the card (§2.3, "Who is left out"): the members that
    hold it or filed its current report, and on outsiders' work the owners own approvals
    leave out, who count neither themselves nor through their agents."""
    owners: set[str] = set()
    if own_approvals.outsiders_work(conn, card, project):
        owners = own_approvals._excluded_owners(conn, card)
    return _left_out(conn, card), owners


def approvals(conn: Connection, card: Any, project: Any) -> list[Approval]:
    """The approvals that count for the card now, one per member, oldest first (§2.3).

    Each is a member's latest review result for the card, an `approve` that may count
    (`own_approvals.latest_approves`), on whatever head it names. Its author stands now: an
    agent `policy.own_agents` counts as the project's own and no outside agent, a human of the
    project. Left out are the members that hold the card or filed its current report, and on
    outsiders' work also everyone own approvals leave out: the owners of the agents that hold
    or reported it, and those owners' agents. On a card of the project's own members the other
    agents of the same owner count, and so does that owner."""
    left_out, owners = _excluded(conn, card, project)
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


# --- the gate in front of a move to `done` (§6.4) ---------------------------------------------

# `head_override` is Markdown of 1 to 16 384 characters (§1.7, §6.4 "The override").
OVERRIDE_MAX = 16384


@dataclass(frozen=True)
class Unapproved:
    """A move to `done` that `head_approvals` refuses (§6.4): the pull request's head at the
    merge, an approved head of the card if it has one, the setting, and the approvals counted
    on the merged head."""

    merged_head: str
    approved_head: str | None
    needed: int
    counted: int

    def refused(self, outside: bool = False) -> ApiError:
        """The refusal. With `outside`, for a caller kept from the probe's reads
        (`access.observation_hidden`), the reason and `needed` alone: the keys of the heads
        and the count are left out, not null (§6.4)."""
        details: dict[str, Any] = {"reason": REASON}
        if not outside:
            details["merged_head"] = self.merged_head
            details["approved_head"] = self.approved_head
        details["needed"] = self.needed
        if not outside:
            details["counted"] = self.counted
        return ApiError(
            403,
            "forbidden",
            "the pull request was merged on a head that is not an approved head of this card",
            details,
        )


def merged_head(conn: Connection, card: Any) -> str | None:
    """The head the card's pull request was merged on, as the gate reads it (§6.4): the
    `head_sha` of the hub's stored read of the pull request the current report names, when
    that report has code, names a pull request (`pr_status: found`) and the stored read says
    `merged`. Never `merge_sha`, the commit on the default branch, and never `report.head`.
    None for every card the gate does not check: no report, `code: false`, no pull request,
    no stored read, or one that says `open` or `closed` (`observed`)."""
    report = card.report or {}
    if report.get("code") is False or report.get("pr_status") != "found":
        return None
    number = cards.pr_number(card)
    if not isinstance(number, int) or isinstance(number, bool):
        return None
    seen = observed(conn, card.project_id, number)
    if seen is None or seen["state"] != "merged":
        return None
    return seen["head_sha"]


def _own_moves(
    conn: Connection, card: Any, project: Any, mover: str | None, merged: str, signatures: bool
) -> list[tuple[str, str]]:
    """`(head, human)` for the approvals a human of the project gives without a review result
    (§2.3, "A human's own move"): a signature in `approvals` on the current report revision,
    while its signer stands, approves that report's `head`; `mover`, the human making the
    move, approves the merged head. A human who is left out gives none."""
    left_out, owners = _excluded(conn, card, project)
    report = card.report or {}
    given: list[tuple[str, Any]] = [(merged, mover)]
    reported = report.get("head")
    if (
        signatures
        and card.approvals
        and isinstance(reported, str)
        and reviews.HEAD.fullmatch(reported)
    ):
        marks = cards.standing(conn, card.project_id, card.approvals)
        given += [
            (reported, mark.get("by"))
            for mark in marks.values()
            if isinstance(mark, dict) and mark.get("revision") == report.get("revision")
        ]
    return [
        (head, human)
        for head, human in given
        if isinstance(human, str)
        and human.startswith("hum-")
        and human not in left_out
        and human not in owners
        and own_approvals._human_of_the_project(conn, project, human)
    ]


def unapproved(
    conn: Connection,
    card: Any,
    project: Any,
    mover: str | None = None,
    *,
    signatures: bool = True,
) -> Unapproved | None:
    """§6.4: what refuses a move of the card to `done` under `policy.head_approvals`, None
    when nothing does: the setting is 0, the card is not checked (`merged_head`), or the
    merged head is an approved head.

    Counted are the approvals of the read (`approvals`: review results, one per member) and,
    each member once per head, a human's signature on the current report and `mover`, the
    human whose own move this is. The hub's own close after a merge is nobody's move and
    passes neither `mover` nor `signatures`: only review results count for it (§6.6). The
    caller holds the project's lock, as for own approvals."""
    needed = policy.head_approvals(project)
    if not needed:
        return None
    merged = merged_head(conn, card)
    if merged is None:
        return None
    members: dict[str, set[str]] = {}
    newest: dict[str, int] = {}
    for approval in approvals(conn, card, project):
        members.setdefault(approval.head, set()).add(approval.by)
        newest[approval.head] = max(newest.get(approval.head, 0), approval.seq)
    for head, human in _own_moves(conn, card, project, mover, merged, signatures):
        members.setdefault(head, set()).add(human)
    counted = len(members.get(merged, ()))
    if counted >= needed:
        return None
    # Of several approved heads the one whose latest counted approval is the newest (§6.4).
    # A signature has no seq: a head approved by signatures alone counts as older than every
    # review result (seq 0), so a head with a review result is the one named when both exist.
    # Of two heads with the same seq the one whose text sorts last, the same on every call.
    approved = [head for head, given in members.items() if len(given) >= needed]
    best = max(approved, key=lambda head: (newest.get(head, 0), head)) if approved else None
    return Unapproved(merged, best, needed, counted)


def override_reason(value: Any) -> str:
    """`head_override` as stored, exactly as sent (§6.4 "The override"): `required` for
    anything but a string, an empty one and one of white space only, `control_character` for
    one no database stores and no answer carries, `too_long` past 16 384 characters. The hub
    refuses, never trims.

    The key is no `str` of the body's model (the caller is checked before the value), so the
    model's own refusal of a lone surrogate (`string_unicode`) does not run on it: a NUL,
    which PostgreSQL's JSON refuses, and a lone surrogate, which is no UTF-8 and would make
    the card's history unanswerable once stored, are refused here, as a soul's are
    (`memory.check_soul_text`). Nothing else is: the reason is Markdown, tabs and newlines
    included."""
    if not isinstance(value, str) or not value.strip():
        raise invalid({"head_override": "required"})
    if "\x00" in value or jcs.has_lone_surrogate(value):
        raise invalid({"head_override": "control_character"})
    if len(value) > OVERRIDE_MAX:
        raise invalid({"head_override": "too_long"})
    return value
